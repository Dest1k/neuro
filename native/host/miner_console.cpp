// SPDX-License-Identifier: MIT
#include "neuro/miner_console.hpp"
#include "neuro/compute_suspend.hpp"
#include "neuro/fullk.hpp"
#include "neuro/inference_gate.hpp"

#include <algorithm>
#include <chrono>
#include <cmath>
#include <iomanip>
#include <iostream>
#include <sstream>
#include <thread>
#include <utility>

#ifdef _WIN32
#ifndef NOMINMAX
#define NOMINMAX
#endif
#include <windows.h>
#endif

namespace neuro::ui {
namespace {
using std::string;
using std::to_string;

// Remote fields must not change terminal state or introduce extra log lines.
string safe(string text) {
    for (char& ch : text)
        if (ch < 32 || ch > 126) ch = '?';
    return text;
}

string reason(const string& error) {
    if (error == "tls handshake timed out") return "Нет ответа при установке TLS";
    if (error == "tls handshake failed") return "Не удалось установить TLS";
    if (error.find("certificate") != string::npos || error.find("hostname") != string::npos)
        return "Сертификат пула не прошёл проверку";
    if (error == "authorize timed out") return "Пул не ответил на запрос авторизации";
    if (error == "authorize rejected") return "Пул отказал в доступе. Проверьте аккаунт и воркер";
    if (error == "first job timed out") return "После входа пул не прислал задание";
    if (error == "share ACK timed out") return "Пул не подтвердил отправленную шару вовремя";
    if (error == "pool connection lost") return "Соединение с пулом потеряно";
    if (error == "pool name did not resolve") return "Не удалось определить адрес пула";
    if (error == "pool connect timed out") return "Истекло время подключения к пулу";
    if (error == "pool connection failed") return "Пул не принимает подключение";
    return safe(error);
}

string clock_text(double seconds) {
    auto t = static_cast<std::uint64_t>(seconds);
    std::ostringstream s;
    s << std::setfill('0') << std::setw(2) << t / 3600 << ':' << std::setw(2)
      << t / 60 % 60 << ':' << std::setw(2) << t % 60;
    return s.str();
}

string number(double x, int digits = 1) {
    std::ostringstream s;
    s << std::fixed << std::setprecision(digits) << x;
    return s.str();
}

// All non-ASCII glyphs come from the single-cell UI alphabet below.
string clip(const string& s, int width) {
    std::size_t end = 0;
    while (width-- > 0 && end < s.size()) {
        ++end;
        while (end < s.size() && (s[end] & 0xc0) == 0x80) ++end;
    }
    return s.substr(0, end);
}

string repeat(const char* cell, int count) {
    string s;
    while (count-- > 0) s += cell;
    return s;
}

string graph(const std::deque<double>& values, int width) {
    static const char* bars[] = {"·","▁","▂","▃","▄","▅","▆","▇","█"};
    auto first = values.end() - std::min<int>(width, static_cast<int>(values.size()));
    const double peak = first == values.end() ? 0 : *std::max_element(first, values.end());
    string s = repeat("·", width - static_cast<int>(values.end() - first));
    for (; first != values.end(); ++first)
        s += bars[peak > 0 ? std::clamp(int(std::ceil(*first / peak * 8)), 0, 8) : 0];
    return s;
}

string telemetry(const GpuMetrics& g) {
    string s;
    if (g.utilization >= 0) s += "GPU " + to_string(g.utilization) + "%   ";
    if (g.temperature >= 0) s += to_string(g.temperature) + " °C   ";
    if (g.watts >= 0) s += to_string(g.watts) + " Вт   ";
    if (g.used_mib >= 0 && g.total_mib > 0)
        s += "VRAM " + number(g.used_mib / 1024.) + " / " + number(g.total_mib / 1024.) + " ГиБ";
    return s;
}
} // namespace

Monitor::Monitor(Display config) : display(std::move(config)) {
    display.device = safe(display.device);
    display.endpoint = safe(display.endpoint);
}

void Monitor::sample(host::EngineStats& stats, double elapsed, bool hold, GpuMetrics gpu) {
    string new_job, error;
    {
        std::lock_guard<std::mutex> lock(stats.text_mu);
        phase = stats.phase;
        expected_hashes = display.endpoint.find(".kryptex.network:") != string::npos
            ? std::ldexp(stats.difficulty, 32) : 0.;
        difficulty = stats.difficulty > 0 && stats.difficulty < 1.e15
            ? number(stats.difficulty, stats.difficulty < 1. ? 3 : 0) : "";
        new_job = safe(stats.job_id);
        error = reason(stats.last_error);
    }
    auto event = [&](const string& text) {
        events.push_front(clock_text(elapsed) + "   " + text);
        if (events.size() > 5) events.pop_back();
    };
    const int current = stats.inference_duty.load();
    if (current != duty && current < 1)
        event(current == -1 ? "Нет сигнала инференса" : "GPU уступлен инференсу");
    if (duty <= 0 && current > 0) event("Инференс разрешил вычисления");
    if ((current > 0) != (duty > 0)) samples.clear();
    duty = current;
    if (hold != paused) {
        event(hold ? "Вычисления на паузе" : "Вычисления возобновлены");
        samples.clear();
    }
    paused = hold;
    sensors = gpu;
    if (!error.empty() && error != problem) event(error);
    problem = error;
    retry_ms = stats.retry_ms.load();
    connections = stats.connections.load();
    const auto new_jobs = stats.jobs.load();
    if (new_jobs != jobs || new_job != job) {
        if (!new_job.empty()) event("Получено задание  " + new_job);
        job_since = elapsed;
        job = new_job;
        jobs = new_jobs;
    }
    auto changed = [&](std::uint64_t& prev, std::uint64_t value, const char* label) {
        if (value > prev) event(label + to_string(value - prev));
        prev = value;
    };
    found = stats.found.load();
    stale = stats.stale.load();
    cancelled = stats.cancelled.load();
    changed(sent, stats.submits.load(), "Шар отправлено  +");
    changed(unknown, stats.unknown.load(), "Без подтверждения  +");
    changed(rejected, stats.rejected.load(), "Пул отклонил  +");
    changed(accepted, stats.accepted.load(), "Пул принял  +");
    samples.push_back({elapsed, stats.attempts.load(), stats.tiles.load()});
    while (samples.size() > 2 && elapsed - samples[1].time >= 10.) samples.pop_front();
    history.push_back(tera_macs());
    if (history.size() > 60) history.pop_front();
}

double Monitor::rate(bool tiles) const {
    if (paused || duty == -1 || duty == 0 || samples.size() < 2) return 0;
    const auto& a = samples.front();
    const auto& b = samples.back();
    if (b.time <= a.time) return 0;
    return double(tiles ? b.tiles - a.tiles : b.attempts - a.attempts) / (b.time - a.time);
}

double Monitor::tera_macs() const {
    // Same units as CPPminer cp_pp_mac_rate_from_tiles, based on checked tiles.
    return rate(true) * fullk::hash_rows * fullk::hash_cols * fullk::inner / 1e12;
}

string Monitor::status() const {
    if (phase == "счёт") {
        if (paused) return "ПАУЗА";
        if (duty == -1) return "ПАУЗА / нет сигнала";
        if (duty == 0) return "ПАУЗА / инференс";
        if (duty > 0) return "МАЙНИНГ / допуск " + number(duty / 10., 1) + "%";
        return "МАЙНИНГ";
    }
    if (phase == "переподключение")
        return "ПОВТОР  /  интервал " + to_string((retry_ms + 999) / 1000) + " с";
    if (phase == "ожидание работы") return "ВХОД ВЫПОЛНЕН  /  ждём задание";
    return phase.empty() ? "Запуск" : phase;
}

string Monitor::log_line() const {
    return clock_text(samples.back().time) + "  " + status() + "  " + number(tera_macs(), 3)
        + " TH/s  " + number(rate(false)) + " попыток/с  заданий " + to_string(jobs)
        + (difficulty.empty() ? "" : "  сложность " + difficulty)
        + "  отправлено " + to_string(sent) + "  принято " + to_string(accepted)
        + "  отклонено " + to_string(rejected) + "  " + telemetry(sensors)
        + (problem.empty() ? "" : "  " + problem);
}

std::vector<string> Monitor::lines(int width, int height, bool color) const {
    std::vector<string> rows;
    if (samples.empty() || width <= 0 || height <= 0) return rows;
    width = std::min(width, 108);
    const bool wide = width >= 73;
    const auto& now = samples.back();
    const auto uptime = clock_text(now.time);
    constexpr auto accent = "1;96", bright = "1;97", dim = "90", green = "1;92", amber = "93";
    auto add = [&](const char* style, const string& text) {
        if (int(rows.size()) >= height) return;
        const auto line = clip(text, width);
        rows.push_back(color ? "\x1b[" + string(style) + "m" + line + "\x1b[0m" : line);
    };
    const auto separator = repeat("─", width);
    const auto speed = number(tera_macs(), 3) + " TH/s";
    const auto connection = display.endpoint + (display.tls ? "   TLS" : "   TCP");
    const auto meters = telemetry(sensors);
    const auto ok = "Принято " + to_string(accepted);
    const auto no = "Отклонено " + to_string(rejected);
    const auto sent_text = "Отправлено " + to_string(sent);
    const auto* state_color = !problem.empty() ? "1;91" : paused || job.empty() || duty == 0 || duty == -1 ? amber : green;
    const string state = status() + (paused && phase != "счёт" ? "   ПАУЗА" : "");
    const string keys = string("[P] ") + (paused ? "Продолжить" : "Пауза") + "    [Q] Выход";
    if (height < 15 || width < 56) {
        add(state_color, state + "   " + uptime);
        if (!problem.empty()) add(amber, problem);
        add(bright, speed + "   " + number(rate(false)) + " попыток/с");
        add(green, ok + "   " + no);
        add(accent, keys);
        add("0", connection);
        if (!difficulty.empty()) add("0", "Сложность " + difficulty);
        add("0", meters);
        add("0", sent_text + "   Без ответа " + to_string(unknown));
        add("0", display.device);
        add(dim, "NEURO   /   PEARL   0.4.0");
        return rows;
    }
    const auto title = wide ? "  NEURO   /   PEARL     v0.4.0" : "  NEURO   /   PEARL";
    add(accent, title + string(width - string(title).size() - uptime.size() - 2, ' ') + uptime);
    add(dim, separator);
    add(state_color, "  " + state + "    " + connection);
    if (!problem.empty()) add(amber, "  ! " + problem);
    add("0", "  " + display.device + (wide ? "   " + to_string(display.rows) + "×" + to_string(display.cols) : ""));
    if (!meters.empty()) add(bright, "  " + meters);
    add(dim, separator);
    add(accent, "  " + speed + "    " + graph(history, std::min(60, width - 25)));
    add("0", "  " + number(rate(false)) + " попыток/с    " + number(rate(true) / 1e6, 2)
        + " млн тайлов/с" + (wide ? "    окно до 10 с" : ""));
    add("0", "  Попыток " + to_string(now.attempts) + "    Заданий " + to_string(jobs)
        + (wide ? "    Соединений " + to_string(connections) : ""));
    add(dim, separator);
    add(accepted ? green : bright, "  " + ok + "    " + no + "    " + sent_text);
    add("0", "  Найдено " + to_string(found) + "    Устарело " + to_string(stale)
        + "    Без ответа " + to_string(unknown));
    if (!difficulty.empty() && height - int(rows.size()) >= 3) {
        string estimate;
        if (expected_hashes > 0 && tera_macs() > 0 && now.time - samples.front().time >= 5) {
            const double seconds = expected_hashes / (tera_macs() * 1e12);
            estimate = "    В среднем на шару ~" + (seconds >= 60
                ? number(seconds / 60.) + " мин" : number(seconds) + " с");
        }
        add(bright, "  Сложность " + difficulty + estimate);
    }
    if (height - int(rows.size()) >= 4) {
        add("0", job.empty() ? "  Нет активного задания" :
            "  Задание " + clip(job, 26) + "    " + clock_text(now.time - job_since)
            + (wide ? "    Отмен " + to_string(cancelled) : ""));
    }
    if (height - int(rows.size()) >= 6) {
        add(dim, separator);
        add(accent, "  СОБЫТИЯ   /   с начала сеанса");
        const int slots = std::min<int>(5, height - int(rows.size()) - 2);
        for (int i = 0; i < slots; ++i)
            add(i ? "0" : bright, i < int(events.size()) ? "  " + events[i] : "");
    }
    add(dim, separator);
    add(accent, "  " + keys + "    [Ctrl+C] Завершить");
    return rows;
}

namespace {
struct Terminal {
    bool active = false;
    bool draw_ui = true;
#ifdef _WIN32
    HANDLE out = GetStdHandle(STD_OUTPUT_HANDLE), in = GetStdHandle(STD_INPUT_HANDLE);
    DWORD previous = 0, input = 0;
    int width = 0, height = 0;
    std::vector<string> last;
    explicit Terminal(bool interactive) : draw_ui(interactive) {
        if (!GetConsoleMode(out, &previous) || !GetConsoleMode(in, &input)) return;
        if (!SetConsoleMode(out, previous | ENABLE_PROCESSED_OUTPUT | ENABLE_VIRTUAL_TERMINAL_PROCESSING)) return;
        // Avoid blocking the miner UI when the console window is clicked.
        SetConsoleMode(in, (input | ENABLE_EXTENDED_FLAGS | ENABLE_PROCESSED_INPUT) & ~ENABLE_QUICK_EDIT_MODE);
        active = true;
        if (draw_ui) std::cout << "\x1b[?1049h\x1b[?25l" << std::flush;
    }
    ~Terminal() {
        if (!active) return;
        if (draw_ui) std::cout << "\x1b[0m\x1b[?25h\x1b[?1049l" << std::flush;
        SetConsoleMode(in, input);
        SetConsoleMode(out, previous);
    }
    void keys(std::atomic<bool>& stop, bool release) const {
        if (!active) return;
        DWORD count = 0;
        INPUT_RECORD buffer[32];
        if (!GetNumberOfConsoleInputEvents(in, &count) || !count ||
            !ReadConsoleInputW(in, buffer, std::min<DWORD>(32, count), &count)) return;
        for (DWORD i = 0; i < count; ++i) {
            if (buffer[i].EventType != KEY_EVENT) continue;
            const auto& k = buffer[i].Event.KeyEvent;
            if (!k.bKeyDown || k.wRepeatCount != 1) continue;
            if (k.wVirtualKeyCode == 'Q') { stop.store(true); return; }
            if (k.wVirtualKeyCode == 'P') {
                if (host::compute_suspended()) host::resume_compute();
                else host::suspend_compute(release);
            }
        }
    }
    void draw(const Monitor& monitor) {
        CONSOLE_SCREEN_BUFFER_INFO info{};
        if (!GetConsoleScreenBufferInfo(out, &info)) return;
        const int w = std::max<int>(1, info.srWindow.Right - info.srWindow.Left);
        const int h = info.srWindow.Bottom - info.srWindow.Top + 1;
        string changes;
        if (w != width || h != height) {
            changes = "\x1b[2J";
            last.clear();
            width = w;
            height = h;
        }
        auto current = monitor.lines(w, h, true);
        for (std::size_t i = 0; i < std::max(current.size(), last.size()); ++i) {
            if (i < current.size() && i < last.size() && current[i] == last[i]) continue;
            changes += "\x1b[" + to_string(i+1) + ";1H";
            if (i < current.size()) changes += current[i];
            changes += "\x1b[K";
        }
        std::cout << changes << std::flush;
        last = std::move(current);
    }
#else
    explicit Terminal(bool) {}
    void keys(std::atomic<bool>&, bool) const {}
    void draw(const Monitor&) const {}
#endif
};
} // namespace

void run_console(const Display& display, host::EngineStats& stats, std::atomic<bool>& stop,
                 int max_seconds, int max_attempts, const std::string& stop_path, bool progress) {
    using namespace std::chrono;
    Monitor monitor(display);
    Terminal term(!progress);
    const auto start = steady_clock::now();
    if (!term.active && !progress)
        std::cout << "NEURO 0.4.0  /  PEARL   " << safe(display.endpoint) << (display.tls ? " TLS" : " TCP")
                  << "   " << safe(display.device) << "   " << display.rows << "x" << display.cols
                  << "   Ctrl+C для выхода\n" << std::flush;
    GpuMetrics metrics;
    double next_draw = 0, next_metrics = 0, next_log = 0;
    bool paused = false;
    while (!stop.load()) {
        term.keys(stop, stats.inference_duty.load() == -2);
        if (!stop_path.empty()) {
            std::error_code error;
            if (std::filesystem::exists(stop_path, error) || error) stop.store(true);
        }
        const double elapsed = duration<double>(steady_clock::now() - start).count();
        if ((max_seconds && elapsed >= max_seconds) ||
            (max_attempts && stats.attempts.load() >= static_cast<std::uint64_t>(max_attempts)))
            stop.store(true);
        if (stop.load()) break;
        if (progress) {
            // Pair only *completed* work with the local monotonic clock. No pool,
            // account, job or proof content belongs in a timing trace.
            const auto tiles = stats.tiles.load();
            const auto now_ns = duration_cast<nanoseconds>(steady_clock::now().time_since_epoch()).count();
            if (!host::write_progress_line(std::cout, "NPROG1 " + std::to_string(now_ns) +
                    " " + std::to_string(tiles) + " " + std::to_string(stats.inference_duty.load())))
                stop.store(true);
        } else if (elapsed >= next_draw || paused != host::compute_suspended()) {
            paused = host::compute_suspended();
            if (elapsed >= next_metrics) {
                metrics = gpu_metrics(display.pci_bus);
                next_metrics = elapsed + 1;
            }
            monitor.sample(stats, elapsed, paused, metrics);
            if (term.active) term.draw(monitor);
            else if (elapsed >= next_log) {
                std::cout << monitor.log_line() << '\n' << std::flush;
                next_log = elapsed + (elapsed < 5 ? 1 : 5);
            }
            next_draw = elapsed + .5;
        }
        std::this_thread::sleep_for(milliseconds(50));
    }
}
} // namespace neuro::ui
