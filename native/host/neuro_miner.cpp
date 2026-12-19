// SPDX-License-Identifier: MIT
#include "neuro/miner_engine.hpp"
#include "neuro/attempt_profile.hpp"
#include "neuro/miner_console.hpp"
#include "neuro/inference_gate.hpp"
#include <charconv>
#include <memory>
#include "neuro/compute_suspend.hpp"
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
std::atomic<bool> stop{false};

#ifdef _WIN32
BOOL WINAPI console_stop(DWORD) {
    stop.store(true);
    return TRUE;
}
#endif
void on_signal(int) {
    stop.store(true);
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

struct InvalidConfig {};
[[noreturn]] void fail(const std::string& message) {
    std::cerr << message << '\n';
    throw InvalidConfig{};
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
    const std::string text(value);
    int parsed = 0;
    const auto end = text.data() + text.size();
    const auto result = std::from_chars(text.data(), end, parsed);
    if (result.ec != std::errc{} || result.ptr != end || parsed < 1 || parsed > upper)
        fail(std::string(name) + " требует целого числа от 1 до " + std::to_string(upper) + ".");
    return parsed;
}

void print_usage() {
    std::cerr
        << "На Windows без --config программа читает %LOCALAPPDATA%\\neuro-miner\\miner.local.json.\n"
        << "Этот файл не входит в общий архив. Журнал пишется рядом с ним, не в папку версии.\n"
        << "Ручной запуск: --config путь к своему miner.local.json.\n"
        << "Образец miner.example.json не содержит пула и кошелька.\n"
        << "--wide                   CUDA 1024×8192 для профиля 1024×1024, отдельный журнал.\n"
        << "--batch                  Без инференса. До 8 попыток при 1024×8192, до 32 при 1536×5120.\n"
#if defined(NEURO_GB202GEO1) && defined(NEURO_MINER_CUDA)
        << "GB202GEO1                Эксперимент 1536×6016 задаётся явными rows и cols, отдельным журналом и --batch или контроллером.\n"
#endif
        << "--compact                CUDA 1536×5120 для профиля 1024×1024, отдельный журнал.\n"
        << "                         С --inference-state одна попытка за раз, без него нужен --batch.\n"
        << "--progress               Счётчики NPROG1 для локальных замеров каждые 50 мс.\n"
#if defined(NEURO_GB202GEO1)
        << "--shape-report           Одна запись NSHAPE1 об окончательной форме и режиме исполнения.\n"
#endif
        << "--attempt-timing         Замеры этапов попытки с --drain-events.\n"
        << "--drain-events           NDRAIN1 и NRESUME1 для CUDA с --progress и контроллером.\n"
        << "--drain-tiles ID         NDRAIN2 со счётчиком на уступке для --inference-pipe. ID — 32 знака 0–9, a–f.\n"
        << "--inference-pipe         NIF1 через отдельный stdin. Нужны --progress и --drain-events.\n"
        << "--inference-state FILE   Динамический приоритет инференса. Без свежего сигнала пауза.\n"
        << "--release-context        Выгружать контекст CUDA при длительной паузе инференса.\n"
        << "--journal-per-device     Отдельный журнал для каждого номера GPU.\n"
        << "--stop-file FILE         Завершить работу при появлении файла.\n"
#ifdef NEURO_EXPERIMENTAL_PROOF_WORKER
        << "--proof-worker           Проверять находки отдельно при синхронной работе под управлением канала.\n"
#endif
        << "Дополнительно: --device N выбирает GPU, --cpu считает на процессоре.\n";
}

const char* arg_value(int argc, char** argv, int& index) {
    const std::string text = argv[index];
    const auto eq = text.find('=');
    if (eq != std::string::npos) return argv[index] + eq + 1;
    if (index + 1 >= argc) fail("Параметру не хватает значения.");
    return argv[++index];
}
} // namespace

int run(int argc, char** argv) {
    std::string config_path, inference_path, stop_path;
    bool per_device = false, release_context = false, progress = false, wide = false;
    bool compact = false, batch = false, drain_events = false, timing = false, pipe = false;
    neuro::host::EngineOptions options;
#if defined(NEURO_GB202GEO1)
    bool shape_report = false;
#endif
    std::string drain_generation;
    int device_override = -1;
    bool force_cpu = false;
    for (int i = 1; i < argc; ++i) {
        const std::string arg = argv[i];
        if (arg == "--config" || arg.rfind("--config=", 0) == 0) config_path = arg_value(argc, argv, i);
        else if (arg == "--device" || arg.rfind("--device=", 0) == 0) {
            const std::string value = arg_value(argc, argv, i);
            auto n = std::from_chars(value.data(), value.data()+value.size(), device_override);
            if (n.ec != std::errc{} || n.ptr != value.data()+value.size() || device_override < 0)
                fail("Некорректный номер GPU.");
        } else if (arg == "--inference-state" || arg.rfind("--inference-state=", 0) == 0) {
            inference_path = arg_value(argc, argv, i);
            if (inference_path.empty()) fail("Нужен путь к файлу состояния инференса.");
        } else if (arg == "--stop-file" || arg.rfind("--stop-file=", 0) == 0) {
            stop_path = arg_value(argc, argv, i);
            if (stop_path.empty()) fail("Нужен путь к файлу остановки.");
        } else if (arg == "--journal-per-device") per_device = true;
        else if (arg == "--wide") wide = true;
        else if (arg == "--batch") batch = true;
        else if (arg == "--compact") compact = true;
        else if (arg == "--progress") progress = true;
        else if (arg == "--inference-pipe") pipe = true;
        else if (arg == "--attempt-timing") timing = true;
#ifdef NEURO_EXPERIMENTAL_PROOF_WORKER
        else if (arg == "--proof-worker") {
            if (options.proof_worker) fail("Повтор --proof-worker.");
            options.proof_worker = true;
        }
#endif
#if defined(NEURO_GB202GEO1)
        else if (arg == "--shape-report") shape_report = true;
#endif
        else if (arg == "--drain-events") drain_events = true;
        else if (arg == "--drain-tiles") {
            if (!drain_generation.empty()) fail("Повтор --drain-tiles.");
            drain_generation = arg_value(argc, argv, i);
            if (drain_generation.size() != 32 ||
                drain_generation.find_first_not_of("0123456789abcdef") != std::string::npos)
                fail("Для --drain-tiles нужен идентификатор из 32 знаков 0–9, a–f.");
        }
        else if (arg == "--release-context") release_context = true;
        else if (arg == "--cpu") force_cpu = true;
        else if (arg == "--help" || arg == "-h") {
            print_usage();
            return 2;
        } else {
            fail("Неизвестный параметр. Нужен --config.");
        }
    }
    // Reject malformed bounds before opening the profile, GPU or ledger.
    if (!drain_generation.empty() && !pipe) fail("--drain-tiles требует --inference-pipe.");
    const int max_seconds = bounded_env("NEURO_MAX_SECONDS", 120);
    const int max_attempts = bounded_env("NEURO_MAX_ATTEMPTS", 100000);
    if (config_path.empty()) {
        config_path = user_config_path();
        if (config_path.empty() || !file_readable(config_path)) {
            print_usage();
            return 2;
        }
    }
    Config config = load_config(config_path);
    if (config.journal.empty()) fail("Не задан путь журнала.");
    if (!absolute_path(config.journal)) {
        const auto dir = parent_dir(config_path);
        if (!dir.empty()) config.journal = join_path(dir, config.journal);
    }
    if (device_override >= 0) config.device = device_override;
    if (force_cpu) config.backend = "cpu";
    if (pipe && (!inference_path.empty() || !drain_events || !progress))
        fail("--inference-pipe требует --progress, --drain-events и отдельный stdin без --inference-state.");
    const bool controlled = pipe || !inference_path.empty();
#ifdef NEURO_EXPERIMENTAL_PROOF_WORKER
    if (options.proof_worker) {
        if (batch) fail("--proof-worker несовместим с --batch.");
        if (config.backend != "cuda") fail("--proof-worker требует CUDA.");
        if (!pipe || !progress || !drain_events || drain_generation.empty())
            fail("--proof-worker требует --inference-pipe, --progress, --drain-events и --drain-tiles.");
        if (timing) fail("--proof-worker не сочетается с --attempt-timing.");
    }
#endif
    if (compact) {
        if (wide || (!batch && !controlled) || config.backend != "cuda" ||
            config.rows != 1024 || config.cols != 1024)
            fail("--compact требует --batch или контроллер и исходного профиля CUDA 1024×1024 без --wide.");
        config.rows = 1536;
        config.cols = 5120;
        config.journal += ".compact1536";
    }
    if (wide) {
        if (config.backend != "cuda" || config.rows != 1024 || config.cols != 1024)
            fail("--wide требует исходного профиля CUDA 1024×1024.");
        config.cols = 8192;
        config.journal += ".wide8192";
    }
    if (per_device) config.journal += ".gpu" + std::to_string(config.device);
    if (!stop_path.empty() && std::filesystem::exists(stop_path)) return 0;
    if (!config.saw_wallet || config.wallet.empty())
        config.wallet = env_or_empty(config.wallet_env);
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
    if (config.wallet.empty()) fail("Не задан кошелёк. Положите его в переменную среды, не в общий архив.");
    if (config.backend != "cuda" && config.backend != "cpu") fail("backend должен быть cuda или cpu.");
    if (!neuro::fullk::valid_panel({config.rows, config.cols}) ||
        (config.backend == "cpu" && (config.rows > neuro::fullk::max_dimension ||
                                     config.cols > neuro::fullk::max_dimension)))
        fail("Допустимы размеры от 128 до 1024 с шагом 128. На CUDA при 1024 строках дополнительно доступны "
             "2048, 4096, 8192 и 16384 столбцов, а при 8192 столбцах — 2048, 4096 и 8192 строк. "
             "С --batch или --inference-state также доступен размер 1536×5120.");
    std::string password = "x";
    if (!config.password_env.empty()) {
        const auto value = env_or_empty(config.password_env);
        if (!value.empty()) password = value;
    }
    const bool use_cuda = config.backend == "cuda";
    if (timing && !drain_events) fail("--attempt-timing требует --drain-events.");
    if (drain_events && (!progress || !controlled || !use_cuda || batch))
        fail("--drain-events требует CUDA, --progress и контроллер без --batch.");
    const neuro::fullk::Shape panel{config.rows, config.cols};
    // A controlled compact worker goes through the single-attempt gate.
    // Never queue a standalone group behind a revocable inference grant.
    if (neuro::fullk::compact_panel(panel) && !batch && !controlled)
#ifdef NEURO_GB202GEO1
        fail("Для размера 1536×5120 или 1536×6016 нужен --batch или контроллер.");
#else
        fail("Для размера 1536×5120 нужен --batch или контроллер.");
#endif
    if (batch && (!use_cuda || controlled || release_context ||
                  !neuro::fullk::batch_panel(panel)))
#ifdef NEURO_GB202GEO1
        fail("--batch требует CUDA 1024×8192, 1536×5120 или 1536×6016 без контроллера и --release-context.");
#else
        fail("--batch требует CUDA 1024×8192 или 1536×5120 без контроллера и --release-context.");
#endif
    if (release_context && (!use_cuda || !controlled))
        fail("--release-context требует CUDA и контроллер.");
    neuro::host::EngineStats stats;
    std::unique_ptr<neuro::host::InferenceGate> gate;
    const auto open_gate = [&] {
        neuro::host::InferenceGate::Reclaim reclaim = nullptr;
#ifdef NEURO_MINER_CUDA
        if (release_context) reclaim = &neuro::host::reclaim_idle_cuda_context;
#endif
        gate = std::make_unique<neuro::host::InferenceGate>(
            inference_path, stats.inference_duty, reclaim, drain_events ? &std::cout : nullptr, pipe ? 0 : -1,
            drain_generation.empty() ? nullptr : &stats.tiles, drain_generation);
        options.gate = gate.get();
    };
#ifdef NEURO_EXPERIMENTAL_PROOF_WORKER
    // Validate the actual stdin descriptor before device discovery and ledger creation.
    // Keep this same gate for the sole issuer. Do not consume a grant here.
    if (options.proof_worker) {
        try {
            open_gate();
        } catch (const std::invalid_argument&) {
            fail("--proof-worker требует отдельный канал чтения на stdin.");
        }
    }
#endif
#ifndef NEURO_MINER_CUDA
#ifdef NEURO_EXPERIMENTAL_PROOF_WORKER
    if (options.proof_worker) fail("В этой сборке нет CUDA для --proof-worker.");
#endif
    if (use_cuda) fail("В этой сборке нет CUDA. Запустите с --cpu или соберите Windows-пакет с CUDA.");
#endif
    if (config.tls && !neuro::wire::PoolSession::tls_linked())
        fail("В этой сборке нет TLS с проверкой сертификата. Windows-пакет проверяет имя сервера.");

    std::string device_label = use_cuda ? "GPU " + std::to_string(config.device) : "CPU";
    std::string pci;
#ifdef NEURO_MINER_CUDA
    if (use_cuda) {
        try {
            const int count = neuro::host::cuda_device_count();
            if (config.device < 0 || config.device >= count) fail("Нет такого GPU.");
            device_label += " ";
            device_label += neuro::host::cuda_device_name(config.device);
            pci = neuro::host::cuda_pci_bus(config.device);
        } catch (const std::exception&) {
            fail("Не удалось опросить GPU.");
        }
    }
#else
    (void)use_cuda;
#endif

    neuro::host::AttemptProfile profile;
    if (timing) options.timing = &profile;
    options.shape = {config.rows, config.cols};
    options.pool_host = config.pool_host;
    options.wallet = config.wallet;
    options.worker = config.worker;
    options.password = password;
    options.defer_a_noise = use_cuda;
    options.reserve_group = use_cuda;
#ifdef NEURO_MINER_CUDA
    if (batch) {
        options.result_queue_cap = neuro::host::batch_capacity(panel);
        options.scan_batch = [device = config.device](std::uint32_t count,
                                                      const neuro::host::NextPanel& next,
                                                      const std::function<void()>& pending) {
            return neuro::host::scan_cuda_batch(count, next, device, pending);
        };
    }
#endif
    options.agent = "neuro-miner";
    options.max_attempts = max_attempts;
    neuro::wire::SessionConfig session;
    session.host = config.pool_host;
    session.port = config.pool_port;
    session.tls = config.tls;

#if defined(NEURO_GB202GEO1)
    if (shape_report)
        std::cout << "NSHAPE1 " << options.shape.rows << ' ' << options.shape.cols << ' '
                  << batch << ' '
                  << controlled << ' ' << pipe << ' ' << timing << '\n' << std::flush;
#endif

    std::signal(SIGINT, on_signal);
    std::signal(SIGTERM, on_signal);
#ifdef _WIN32
    SetConsoleCtrlHandler(console_stop, TRUE);
#endif

    neuro::host::Coordinator coordinator;
    neuro::host::MinerLedger ledger(config.journal, config.pool_host);
    neuro::wire::PoolSession pool(session);
    if (controlled && !gate) open_gate();
    const auto compute = [&](const neuro::fullk::Input& input) {
#ifdef NEURO_MINER_CUDA
        if (use_cuda) {
            using neuro::host::TranscriptDownload;
            const auto download = input.device_jackpot ? TranscriptDownload::winner : TranscriptDownload::full;
            const auto compute_one = [&](neuro::host::CudaSample* sample) {
                auto* issue = timing ? &profile.issue : nullptr;
#if defined(NEURO_PININDEX44)
                if (controlled && !batch && input.device_jackpot)
                    return neuro::host::detail::compute_pinned_winner(input, config.device, sample, issue);
#endif
                return neuro::host::compute_cuda(input, config.device, download, sample, issue);
            };
            if (timing && profile.sample) {
                neuro::host::CudaSample sample{};
                auto output = compute_one(&sample);
                profile.sample_us = {sample.initial_us, sample.fullk_us, sample.scan_us,
                                     sample.index_us, sample.winner_us};
                return output;
            }
            return compute_one(nullptr);
        }
#else
        (void)use_cuda;
#endif
        return neuro::fullk::reference(input);
    };

    const neuro::ui::Display display{
        config.pool_host + ":" + std::to_string(config.pool_port), device_label, pci,
        config.tls, config.rows, config.cols};
    std::thread worker([&] {
        neuro::host::run_miner(coordinator, ledger, pool, compute, options, stop, stats);
        stop.store(true);
    });
    try {
        neuro::ui::run_console(display, stats, stop, max_seconds, options.max_attempts, stop_path, progress);
    } catch (...) {
        stop.store(true);
        neuro::host::resume_compute();
        worker.join();
        throw;
    }
    neuro::host::resume_compute();
    worker.join();
    if (timing && !stats.fatal.load()) profile.write(std::cout);
    std::cout << "Сеанс завершён. Заданий " << stats.jobs.load()
              << ", попыток " << stats.attempts.load() << ", тайлов " << stats.tiles.load()
              << ", найдено " << stats.found.load() << ", отправлено " << stats.submits.load()
              << ", принято " << stats.accepted.load() << ", отклонено " << stats.rejected.load()
              << ", устарело " << stats.stale.load() << ", без ответа " << stats.unknown.load() << ".\n";
    if (stats.fatal.load()) {
        for (auto& ch : stats.last_error) if (ch < 32 || ch > 126) ch = '?';
        std::cerr << "Вычисления остановлены. " << stats.last_error << '\n';
        return 1;
    }
    return 0;
}

int main(int argc, char** argv) {
#ifdef _WIN32
    const auto previous = GetConsoleOutputCP();
    if (previous) SetConsoleOutputCP(CP_UTF8);
#endif
    int result = 2;
    try {
        result = run(argc, argv);
    } catch (const InvalidConfig&) {
        result = 2;
    } catch (const std::exception& e) {
        const std::string error = e.what();
        if (error.rfind("miner ledger:", 0) == 0)
            std::cerr << "Не удалось открыть журнал. Проверьте, не запущена ли другая копия. "
                      << "Сохраните журнал и его каталог .cold.\n" << error << '\n';
        else
            std::cerr << "Запуск прерван. Проверьте конфигурацию и доступ к файлам.\n";
    }
#ifdef _WIN32
    if (previous) SetConsoleOutputCP(previous);
#endif
    return result;
}
