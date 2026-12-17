// SPDX-License-Identifier: MIT
#include "neuro/miner_engine.hpp"
#include "neuro/fullk.hpp"

#ifdef NEURO_MINER_CUDA
#include "neuro/mining_cuda.hpp"
#endif

#include <atomic>
#include <chrono>
#include <csignal>
#include <cstdlib>
#include <cstring>
#include <fstream>
#include <iostream>
#include <mutex>
#include <stdexcept>
#include <string>
#include <thread>

#ifdef _WIN32
#ifndef NOMINMAX
#define NOMINMAX
#endif
#include <windows.h>
#endif

namespace {
std::atomic<bool>* g_stop = nullptr;

#ifdef _WIN32
BOOL WINAPI console_stop(DWORD) {
    if (g_stop) g_stop->store(true);
    return TRUE;
}
#endif
void on_signal(int) {
    if (g_stop) g_stop->store(true);
}

struct Config {
    std::string pool_host;
    int pool_port = 0;
    bool tls = false;
    bool saw_wallet = false;
    std::string wallet;
    std::string wallet_env = "NEURO_WALLET";
    std::string worker;
    std::string password_env;
    int device = 0;
    std::string backend = "cuda";
    int rows = 1024;
    int cols = 1024;
    std::string journal = "neuro-miner.ledger";
};

void fail(const std::string& message) {
    std::cerr << message << '\n';
    std::exit(2);
}

struct Cursor {
    const std::string& text;
    std::size_t at = 0;
    void skip() {
        while (at < text.size() && (text[at] == ' ' || text[at] == '\n' || text[at] == '\r' || text[at] == '\t'))
            ++at;
    }
    char get() {
        skip();
        if (at >= text.size()) throw std::runtime_error("конфиг обрезан");
        return text[at++];
    }
    char peek() {
        skip();
        if (at >= text.size()) throw std::runtime_error("конфиг обрезан");
        return text[at];
    }
};

std::string parse_string(Cursor& cursor) {
    if (cursor.get() != '"') throw std::runtime_error("ожидалась строка");
    std::string out;
    while (cursor.at < cursor.text.size()) {
        const char c = cursor.text[cursor.at++];
        if (c == '"') return out;
        if (c == '\\') {
            if (cursor.at >= cursor.text.size()) throw std::runtime_error("битая строка");
            const char esc = cursor.text[cursor.at++];
            if (esc == '"' || esc == '\\' || esc == '/') out.push_back(esc);
            else if (esc == 'n') out.push_back('\n');
            else if (esc == 't') out.push_back('\t');
            else if (esc == 'r') out.push_back('\r');
            else throw std::runtime_error("неподдерживаемое экранирование");
        } else if (static_cast<unsigned char>(c) < 0x20) {
            throw std::runtime_error("управляющий символ в строке");
        } else {
            out.push_back(c);
        }
    }
    throw std::runtime_error("строка не закрыта");
}

int parse_int(Cursor& cursor) {
    cursor.skip();
    std::size_t end = cursor.at;
    if (end < cursor.text.size() && cursor.text[end] == '-') throw std::runtime_error("отрицательное число");
    if (end >= cursor.text.size() || cursor.text[end] < '0' || cursor.text[end] > '9')
        throw std::runtime_error("ожидалось число");
    long value = 0;
    while (end < cursor.text.size() && cursor.text[end] >= '0' && cursor.text[end] <= '9') {
        value = value * 10 + (cursor.text[end] - '0');
        if (value > 1000000) throw std::runtime_error("слишком большое число");
        ++end;
    }
    cursor.at = end;
    return static_cast<int>(value);
}

bool parse_bool(Cursor& cursor) {
    cursor.skip();
    if (cursor.text.compare(cursor.at, 4, "true") == 0) {
        cursor.at += 4;
        return true;
    }
    if (cursor.text.compare(cursor.at, 5, "false") == 0) {
        cursor.at += 5;
        return false;
    }
    throw std::runtime_error("ожидалось true или false");
}

void assign(Config& config, const std::string& key, Cursor& cursor) {
    if (key == "pool_host") config.pool_host = parse_string(cursor);
    else if (key == "pool_port") config.pool_port = parse_int(cursor);
    else if (key == "tls") config.tls = parse_bool(cursor);
    else if (key == "wallet") {
        config.wallet = parse_string(cursor);
        config.saw_wallet = true;
    }
    else if (key == "wallet_env") config.wallet_env = parse_string(cursor);
    else if (key == "worker") config.worker = parse_string(cursor);
    else if (key == "password_env") config.password_env = parse_string(cursor);
    else if (key == "device") config.device = parse_int(cursor);
    else if (key == "backend") config.backend = parse_string(cursor);
    else if (key == "rows") config.rows = parse_int(cursor);
    else if (key == "cols") config.cols = parse_int(cursor);
    else if (key == "journal") config.journal = parse_string(cursor);
    else throw std::runtime_error("неизвестный параметр: " + key);
}

Config load_config(const std::string& path) {
    std::ifstream input(path, std::ios::binary);
    if (!input) fail("Не удалось открыть конфиг.");
    std::string text((std::istreambuf_iterator<char>(input)), std::istreambuf_iterator<char>());
    if (text.size() > 8192) fail("Конфиг длиннее 8192 байт.");
    Cursor cursor{text};
    if (cursor.get() != '{') fail("Конфиг должен быть одним JSON-объектом.");
    Config config;
    bool any = false;
    while (cursor.peek() != '}') {
        if (any) {
            if (cursor.get() != ',') fail("В конфиге пропущена запятая.");
        }
        any = true;
        const auto key = parse_string(cursor);
        if (cursor.get() != ':') fail("В конфиге пропущено двоеточие.");
        try { assign(config, key, cursor); }
        catch (const std::exception& error) { fail(error.what()); }
    }
    if (cursor.get() != '}') fail("Конфиг не закрыт.");
    cursor.skip();
    if (cursor.at != cursor.text.size()) fail("После конфига есть лишний текст.");
    return config;
}

std::string env_or_empty(const std::string& name) {
    if (name.empty()) return {};
    const char* value = std::getenv(name.c_str());
    return value ? std::string(value) : std::string();
}

bool file_readable(const std::string& path) {
    std::ifstream input(path, std::ios::binary);
    return static_cast<bool>(input);
}

std::string user_config_path() {
#ifdef _WIN32
    const char* local = std::getenv("LOCALAPPDATA");
    if (!local || !*local) return {};
    std::string path = local;
    const char sep = path.find('/') != std::string::npos && path.find('\\') == std::string::npos ? '/' : '\\';
    if (path.back() != '\\' && path.back() != '/') path.push_back(sep);
    path += "neuro-miner";
    path.push_back(sep);
    path += "miner.local.json";
    return path;
#else
    return {};
#endif
}

bool absolute_path(const std::string& path) {
    if (path.size() >= 2 && ((path[0] >= 'A' && path[0] <= 'Z') || (path[0] >= 'a' && path[0] <= 'z')) &&
        path[1] == ':')
        return true;
    return !path.empty() && (path[0] == '/' || path[0] == '\\');
}

std::string parent_dir(const std::string& path) {
    const auto pos = path.find_last_of("\\/");
    if (pos == std::string::npos) return {};
    return path.substr(0, pos);
}

std::string join_path(const std::string& dir, const std::string& name) {
    if (dir.empty()) return name;
    const char sep = dir.find('\\') != std::string::npos ? '\\' : '/';
    if (dir.back() == '\\' || dir.back() == '/') return dir + name;
    return dir + sep + name;
}

int bounded_env(const char* name, int upper) {
    const char* value = std::getenv(name);
    if (!value || !*value) return 0;
    const int parsed = std::atoi(value);
    if (parsed < 1 || parsed > upper) return 0;
    return parsed;
}

void print_usage() {
    std::cerr
        << "На Windows без --config программа читает %LOCALAPPDATA%\\neuro-miner\\miner.local.json.\n"
        << "Этот файл не входит в общий архив. Журнал пишется рядом с ним, не в папку версии.\n"
        << "Ручной запуск: --config путь к своему miner.local.json.\n"
        << "Образец miner.example.json не содержит пула и кошелька.\n"
        << "Дополнительно: --device N выбирает GPU, --cpu считает на процессоре.\n";
}

const char* arg_value(int argc, char** argv, int& index) {
    const std::string text = argv[index];
    const auto eq = text.find('=');
    if (eq != std::string::npos) return text.c_str() + eq + 1;
    if (index + 1 >= argc) fail("Параметру не хватает значения.");
    return argv[++index];
}
} // namespace

int main(int argc, char** argv) {
#ifdef _WIN32
    SetConsoleOutputCP(65001);
    SetConsoleCP(65001);
#endif
    std::string config_path;
    int device_override = -1;
    bool force_cpu = false;
    for (int i = 1; i < argc; ++i) {
        const std::string arg = argv[i];
        if (arg == "--config" || arg.rfind("--config=", 0) == 0) config_path = arg_value(argc, argv, i);
        else if (arg == "--device" || arg.rfind("--device=", 0) == 0) device_override = std::atoi(arg_value(argc, argv, i));
        else if (arg == "--cpu") force_cpu = true;
        else if (arg == "--help" || arg == "-h") {
            print_usage();
            return 2;
        } else {
            fail("Неизвестный параметр. Нужен --config.");
        }
    }
    if (config_path.empty()) {
        config_path = user_config_path();
        if (config_path.empty() || !file_readable(config_path)) {
            print_usage();
            return 2;
        }
    }
    Config config = load_config(config_path);
    if (!absolute_path(config.journal)) {
        const auto dir = parent_dir(config_path);
        if (!dir.empty()) config.journal = join_path(dir, config.journal);
    }
    if (device_override >= 0) config.device = device_override;
    if (force_cpu) config.backend = "cpu";
    try {
        const auto identity = neuro::host::kryptex_identity(config.pool_host, config.wallet, config.worker);
        config.wallet = identity.login;
        config.worker = identity.worker;
    } catch (const std::invalid_argument&) {
        fail("Запись Kryptex login/worker неоднозначна.");
    }
    if (config.pool_host.empty()) fail("Не задан адрес пула.");
    if (config.pool_port < 1 || config.pool_port > 65535) fail("Не задан порт пула.");
    if (config.worker.empty()) fail("Не задан воркер.");
    if (!config.saw_wallet || config.wallet.empty()) {
        config.wallet = env_or_empty(config.wallet_env);
        config.saw_wallet = !config.wallet.empty();
    }
    if (config.wallet.empty()) fail("Не задан кошелёк. Положите его в переменную среды, не в общий архив.");
    if (config.backend != "cuda" && config.backend != "cpu") fail("backend должен быть cuda или cpu.");
    if (config.journal.empty()) fail("Не задан путь журнала.");
    if (config.rows < 128 || config.cols < 128 || config.rows > 1024 || config.cols > 1024 ||
        config.rows % 128 != 0 || config.cols % 128 != 0)
        fail("Размер матрицы должен быть кратен 128, от 128 до 1024. Рабочий размер в образце — 1024.");
    std::string password = "x";
    if (!config.password_env.empty()) {
        const auto value = env_or_empty(config.password_env);
        if (!value.empty()) password = value;
    }
    const bool use_cuda = config.backend == "cuda";
#ifndef NEURO_MINER_CUDA
    if (use_cuda) fail("В этой сборке нет CUDA. Запустите с --cpu или соберите Windows-пакет с CUDA.");
#endif
    if (config.tls && !neuro::wire::PoolSession::tls_linked())
        fail("В этой сборке нет TLS с проверкой сертификата. Windows-пакет проверяет имя сервера.");

    std::string device_label = std::to_string(config.device);
#ifdef NEURO_MINER_CUDA
    if (use_cuda) {
        try {
            const int count = neuro::host::cuda_device_count();
            if (config.device < 0 || config.device >= count) fail("Нет такого GPU.");
            device_label += " ";
            device_label += neuro::host::cuda_device_name(config.device);
        } catch (const std::exception&) {
            fail("Не удалось опросить GPU.");
        }
    }
#else
    (void)use_cuda;
#endif

    neuro::host::EngineOptions options;
    options.shape = {config.rows, config.cols};
    options.pool_host = config.pool_host;
    options.wallet = config.wallet;
    options.worker = config.worker;
    options.password = password;
    options.defer_a_noise = use_cuda;
    options.agent = "neuro-miner";
    if (options.max_attempts == 0) options.max_attempts = bounded_env("NEURO_MAX_ATTEMPTS", 100000);
    const int max_seconds = bounded_env("NEURO_MAX_SECONDS", 120);
    neuro::wire::SessionConfig session;
    session.host = config.pool_host;
    session.port = config.pool_port;
    session.tls = config.tls;

    std::atomic<bool> stop{false};
    g_stop = &stop;
    std::signal(SIGINT, on_signal);
    std::signal(SIGTERM, on_signal);
#ifdef _WIN32
    SetConsoleCtrlHandler(console_stop, TRUE);
#endif

    neuro::host::Coordinator coordinator;
    neuro::host::MinerLedger ledger(config.journal, config.pool_host);
    neuro::wire::PoolSession pool(session);
    neuro::host::EngineStats stats;
    const auto compute = [&](const neuro::fullk::Input& input) {
#ifdef NEURO_MINER_CUDA
        if (use_cuda) return neuro::host::compute_cuda(input, config.device);
#else
        (void)use_cuda;
#endif
        return neuro::fullk::reference(input);
    };

    std::cout << "neuro-miner\n"
              << "Устройство: " << device_label << "\n"
              << "Бэкенд: " << (use_cuda ? "cuda" : "cpu") << "\n"
              << "Размер: " << config.rows << "x" << config.cols
              << " (это размер работы, не размер пробного доказательства 128)\n"
              << "Скорость ниже — проверенные попытки и тайлы, не хешрейт пула.\n"
              << "Ctrl+C завершает текущую попытку и выходит.\n";

    std::thread worker([&] {
        neuro::host::run_miner(coordinator, ledger, pool, compute, options, stop, stats);
    });
    auto last = std::chrono::steady_clock::now();
    const auto started = last;
    auto last_attempts = stats.attempts.load();
    auto last_tiles = stats.tiles.load();
    while (!stop.load()) {
        std::this_thread::sleep_for(std::chrono::milliseconds(1000));
        if (max_seconds > 0 &&
            std::chrono::duration_cast<std::chrono::seconds>(std::chrono::steady_clock::now() - started).count() >=
                max_seconds)
            stop.store(true);
        if (options.max_attempts > 0 &&
            stats.attempts.load() >= static_cast<std::uint64_t>(options.max_attempts))
            stop.store(true);
        if (stop.load()) break;
        const auto now = std::chrono::steady_clock::now();
        const auto attempts = stats.attempts.load();
        const auto tiles = stats.tiles.load();
        const double seconds = std::chrono::duration<double>(now - last).count();
        const double attempt_rate = seconds > 0 ? static_cast<double>(attempts - last_attempts) / seconds : 0;
        const double tile_rate = seconds > 0 ? static_cast<double>(tiles - last_tiles) / seconds : 0;
        last = now;
        last_attempts = attempts;
        last_tiles = tiles;
        std::string phase, job, error;
        {
            std::lock_guard<std::mutex> lock(stats.text_mu);
            phase = stats.phase;
            job = stats.job_id;
            error = stats.last_error;
        }
        std::cout << phase << " | задача " << (job.empty() ? "-" : job)
                  << " | " << attempt_rate << " попыток/с | " << tile_rate << " тайлов/с"
                  << " | принято " << stats.accepted.load()
                  << " | отклонено " << stats.rejected.load()
                  << " | устарело " << stats.stale.load()
                  << " | неизвестно " << stats.unknown.load();
        if (!error.empty()) std::cout << " | " << error;
        std::cout << '\n';
    }
    worker.join();
    std::cout << "Останов. Попыток " << stats.attempts.load()
              << ", принято " << stats.accepted.load()
              << ", отклонено " << stats.rejected.load()
              << ", устарело " << stats.stale.load()
              << ", неизвестно " << stats.unknown.load() << ".\n";
    return 0;
}
