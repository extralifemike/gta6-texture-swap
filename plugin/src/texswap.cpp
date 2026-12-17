// texswap: replaces or adds GTA VI textures (PC 1.0.2.1 under Vodka, loaded by VISE) without changing
// any game file. Copyright (C) 2026 extralifemike. GPL-3.0-only (see LICENSE).
//
// Put texture files (.dgtex, made with dgtex.py) in plugins\texswap\. Each one says what it does:
//   replace: a game texture (by key) takes the file's data everywhere it is used;
//   add:     a new texture with a key of its own, which a model can ask for by name.
//
// How it works (found on 1.0.2.1; see README):
//   - Each texture pool (.ttpf) starts with a chunk table (where each piece of the pool's address space
//     is in the file) and an index: a header with the texture count, 16-byte records (size, format,
//     address) and sorted 8-byte keys. The game reads the index with three plain DirectStorage reads.
//     This plugin answers those reads from memory: replaced textures get a new address, added ones are
//     appended (their keys sort after the pool's last key).
//   - The new data lives past the end of the pool's file and address space. The game keeps its own
//     copy of the chunk table, pointed at by a small record next to the pool's DirectStorage file
//     object; the plugin points that record at a longer table that also maps the new data.
//   - When the game reads the new data, the plugin hands it the bytes from memory.
// Undo: delete plugins\texswap.asi, or the .dgtex files in plugins\texswap\.

#include <Windows.h>

#include <vise.hpp>

#include <algorithm>
#include <atomic>
#include <chrono>
#include <cstdarg>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <cwchar>
#include <deque>
#include <filesystem>
#include <memory>
#include <mutex>
#include <string>
#include <thread>
#include <vector>

namespace {

constexpr const char* kVersion = "0.7.2";
constexpr DWORD kScarlettImageSize = 0x0B06D000u;  // GTA VI 1.0.2.1 (Vodka)
constexpr DWORD kScarlettTimestamp = 0x6AF783D4u;
constexpr uintptr_t kGetFactoryIatRva = 0x6793FB8;
constexpr GUID kFactoryIid = {0x62959D11, 0xD45F, 0x4884, {0xA0, 0xA3, 0xF7, 0x86, 0x2E, 0xA2, 0x43, 0xAE}};
constexpr int kOpenFileSlot = 4, kCreateQueueSlot = 10, kEnqueueSlot = 3;
constexpr uint64_t kZlib = 1;
constexpr uint64_t kMemorySource = 1ull << 22;
constexpr const wchar_t* kGameFolderFallback = L"C:\\Games\\Grand Theft Auto VI\\game";
constexpr uint32_t kHead = 512;                // .dgtex header size
constexpr uint32_t kRecordBytesPerAdd = 256;   // added to the ETPF header's 4th number per added texture (seen to work; meaning unknown)
constexpr uint32_t kReplace = 1, kAdd = 2;

const vise_host_api_v1* g_host_api = nullptr;
vise_handle_t g_tick{};
std::thread g_thread;
std::atomic<bool> g_stop{false};
ULONGLONG g_t0 = 0;
uintptr_t g_game = 0;

double secs() { return (GetTickCount64() - g_t0) / 1000.0; }

std::string fmt(const char* f, ...) {
    char buf[1024];
    va_list ap;
    va_start(ap, f);
    std::vsnprintf(buf, sizeof(buf), f, ap);
    va_end(ap);
    return buf;
}

std::string narrow(const std::wstring& w) {
    std::string s;
    for (wchar_t c : w) s.push_back(c < 128 ? char(c) : '?');
    return s;
}

std::mutex g_out_mx;
HANDLE g_file = INVALID_HANDLE_VALUE;
std::deque<std::string> g_vise_lines;

void out(const std::string& s, bool to_vise = true) noexcept {
    try {
        std::lock_guard<std::mutex> lk(g_out_mx);
        if (g_file != INVALID_HANDLE_VALUE) {
            const std::string line = fmt("[%8.2f s] ", secs()) + s + "\r\n";
            DWORD w = 0;
            WriteFile(g_file, line.data(), DWORD(line.size()), &w, nullptr);
        }
        if (to_vise && g_vise_lines.size() < 300) g_vise_lines.push_back(s);
    } catch (...) {
    }
}

bool readable_ptr(const void* p, size_t n, bool exec) {
    MEMORY_BASIC_INFORMATION mbi{};
    if (!p || !VirtualQuery(p, &mbi, sizeof(mbi)) || mbi.State != MEM_COMMIT || (mbi.Protect & (PAGE_GUARD | PAGE_NOACCESS)))
        return false;
    if (exec && !(mbi.Protect & (PAGE_EXECUTE | PAGE_EXECUTE_READ | PAGE_EXECUTE_READWRITE | PAGE_EXECUTE_WRITECOPY)))
        return false;
    return static_cast<const uint8_t*>(p) + n <= static_cast<const uint8_t*>(mbi.BaseAddress) + mbi.RegionSize;
}

bool safe_copy(void* dst, const void* src, size_t n) {
    __try {
        std::memcpy(dst, src, n);
        return true;
    } __except (EXCEPTION_EXECUTE_HANDLER) {
        return false;
    }
}

uint64_t word_at(const void* p) {
    uint64_t v = 0;
    safe_copy(&v, p, 8);
    return v;
}

bool pe_matches(uintptr_t base) {
    if (!readable_ptr(reinterpret_cast<const void*>(base), sizeof(IMAGE_DOS_HEADER), false)) return false;
    const auto* dos = reinterpret_cast<const IMAGE_DOS_HEADER*>(base);
    if (dos->e_magic != IMAGE_DOS_SIGNATURE || dos->e_lfanew < 0 || dos->e_lfanew > 0x1000) return false;
    const auto* nt = reinterpret_cast<const IMAGE_NT_HEADERS64*>(base + dos->e_lfanew);
    if (!readable_ptr(nt, sizeof(*nt), false)) return false;
    return nt->Signature == IMAGE_NT_SIGNATURE && nt->OptionalHeader.Magic == IMAGE_NT_OPTIONAL_HDR64_MAGIC &&
           nt->OptionalHeader.SizeOfImage == kScarlettImageSize && nt->FileHeader.TimeDateStamp == kScarlettTimestamp;
}

uintptr_t game_base() {
    uintptr_t cursor = 0x10000u;
    MEMORY_BASIC_INFORMATION mbi{};
    while (VirtualQuery(reinterpret_cast<const void*>(cursor), &mbi, sizeof(mbi)) != 0u) {
        const uintptr_t base = reinterpret_cast<uintptr_t>(mbi.BaseAddress);
        const uintptr_t next = base + mbi.RegionSize;
        if (mbi.State == MEM_COMMIT && mbi.AllocationBase == mbi.BaseAddress && !(mbi.Protect & (PAGE_GUARD | PAGE_NOACCESS)) &&
            pe_matches(base))
            return base;
        if (next <= cursor) break;
        cursor = next;
    }
    return 0;
}

bool read_at(HANDLE h, uint64_t at, void* buf, DWORD n) {
    LARGE_INTEGER li;
    li.QuadPart = LONGLONG(at);
    DWORD got = 0;
    return SetFilePointerEx(h, li, nullptr, FILE_BEGIN) && ReadFile(h, buf, n, &got, nullptr) && got == n;
}

bool read_file(const std::filesystem::path& p, std::vector<uint8_t>& data) {
    HANDLE h = CreateFileW(p.c_str(), GENERIC_READ, FILE_SHARE_READ, nullptr, OPEN_EXISTING, 0, nullptr);
    if (h == INVALID_HANDLE_VALUE) return false;
    LARGE_INTEGER sz{};
    GetFileSizeEx(h, &sz);
    bool ok = sz.QuadPart > 0 && sz.QuadPart < (1ll << 30);
    if (ok) {
        data.resize(size_t(sz.QuadPart));
        ok = read_at(h, 0, data.data(), DWORD(data.size()));
    }
    CloseHandle(h);
    return ok;
}

uint64_t chunk_word(uint64_t file_at, uint64_t virtual_at) { return (file_at / 256) | ((virtual_at / 4096) << 30); }

// ---- the plan: what each pool's index and chunk table become ---------------------------------------
struct Item {
    uint32_t action = 0, align = 4096;
    uint64_t key = 0;
    uint8_t record[16]{};
    std::vector<uint32_t> pieces;
    std::vector<uint8_t> data;
    std::wstring pool, file;
};

struct PoolPlan {
    std::wstring rel;  // e.g. data\ttdb\props\ttdb_props_0_3.ttpf
    bool in_pack = false;
    uint64_t file_size = 0, virtual_size = 0, etpf = 0, new_virtual_size = 0;
    uint32_t textures = 0, chunk_count = 0, replaced = 0, added = 0;
    alignas(16) uint8_t header[16]{};
    std::vector<uint8_t> records;      // (textures + added) x 16
    std::vector<uint64_t> keys;        // textures + added
    std::vector<uint64_t> chunks;      // the file's chunk table
    std::vector<uint64_t> new_chunks;  // with the new data mapped
    std::vector<uint8_t> region;       // the new data, served for file offsets [file_size, file_size + region.size())
    struct Span {
        uint64_t at, size, key;
    };
    std::vector<Span> spans;           // where each texture's data is in the region
    std::atomic<void*> file_obj{nullptr};
    std::atomic<bool> swapped{false};
    std::atomic<ULONGLONG> keys_served{0};
    std::atomic<int> reads{0};
    uint64_t* new_table = nullptr;
};
std::vector<std::unique_ptr<PoolPlan>> g_pools;

std::string load_item(const std::filesystem::path& p, Item& it) {
    std::vector<uint8_t> b;
    if (!read_file(p, b)) return "cannot read it";
    uint32_t version = 0, size = 0, npieces = 0;
    uint16_t plen = 0;
    if (b.size() < kHead || std::memcmp(b.data(), "DGTX", 4) != 0) return "not a .dgtex file";
    std::memcpy(&version, &b[4], 4);
    if (version != 2) return fmt("version %u (this plugin reads version 2; remake it with the current dgtex.py)", version);
    std::memcpy(&it.action, &b[8], 4);
    std::memcpy(&it.align, &b[12], 4);
    std::memcpy(&it.key, &b[16], 8);
    std::memcpy(it.record, &b[24], 16);
    std::memcpy(&size, &b[40], 4);
    std::memcpy(&npieces, &b[44], 4);
    std::memcpy(&plen, &b[176], 2);
    if (it.action != kReplace && it.action != kAdd) return "unknown action";
    if (it.align != 4096 && it.align != 65536) return "bad alignment";
    if (npieces == 0 || npieces > 32 || plen == 0 || plen > 300 || b.size() != size_t(kHead) + size) return "damaged header";
    uint64_t sum = 0;
    for (uint32_t i = 0; i < npieces; ++i) {
        uint32_t s = 0;
        std::memcpy(&s, &b[48 + i * 4], 4);
        if (s == 0 || s % 4096) return "a piece is not a whole number of 4 KiB pages";
        it.pieces.push_back(s);
        sum += s;
    }
    if (sum != size) return "the pieces do not add up to the data";
    for (uint16_t i = 0; i < plen; ++i) it.pool.push_back(wchar_t(b[178 + i]));
    it.data.assign(b.begin() + kHead, b.end());
    it.file = p.filename().wstring();
    return {};
}

std::string plan_pool(const std::filesystem::path& root, PoolPlan& p, std::vector<Item*>& items) {
    const std::filesystem::path path = root / p.rel;
    HANDLE h = CreateFileW(path.c_str(), GENERIC_READ, FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE, nullptr, OPEN_EXISTING, 0, nullptr);
    if (h == INVALID_HANDLE_VALUE) return "cannot open the pool";
    struct Closer {
        HANDLE h;
        ~Closer() { CloseHandle(h); }
    } closer{h};
    LARGE_INTEGER size{};
    GetFileSizeEx(h, &size);
    p.file_size = uint64_t(size.QuadPart);
    uint8_t head[16];
    if (!read_at(h, 0, head, 16) || std::memcmp(head, "RDS5", 4) != 0) return "no RDS5 head";
    std::memcpy(&p.chunk_count, head + 4, 4);
    uint64_t size_word = 0;
    std::memcpy(&size_word, head + 8, 8);
    p.virtual_size = size_word & 0x00FFFFFFFFFFFFFFull;
    if (p.chunk_count < 3 || p.chunk_count > 4000000) return "impossible chunk count";
    p.chunks.resize(p.chunk_count);
    if (!read_at(h, 16, p.chunks.data(), DWORD(p.chunk_count * 8))) return "cannot read the chunk table";
    p.etpf = (24 + uint64_t(p.chunk_count - 1) * 8 + 255) / 256 * 256;
    if (!read_at(h, p.etpf, p.header, 16) || std::memcmp(p.header, "ETPF", 4) != 0) return "no ETPF header";
    uint32_t record_bytes = 0;
    std::memcpy(&p.textures, p.header + 8, 4);
    std::memcpy(&record_bytes, p.header + 12, 4);
    const uint32_t n = p.textures;
    if (n == 0 || n > 1000000) return "impossible texture count";
    p.records.resize(size_t(n) * 16);
    p.keys.resize(n);
    if (!read_at(h, p.etpf + 16, p.records.data(), n * 16) || !read_at(h, p.etpf + 16 + uint64_t(n) * 16, p.keys.data(), n * 8))
        return "cannot read the records or keys";
    const uint64_t end = p.chunks.back();
    if ((end & 0x3FFFFFF) * 256 != p.file_size || (end >> 30 & 0x3FFFFF) * 4096 != p.virtual_size || p.virtual_size % 4096)
        return "the chunk table's end word is not what this plugin expects";
    for (uint32_t i = 1; i < n; ++i)
        if (p.keys[i] <= p.keys[i - 1]) return "the pool's keys are not sorted";

    // Replaced textures first (their places in the index stay), then added ones in key order.
    std::stable_sort(items.begin(), items.end(), [](const Item* a, const Item* b) {
        return a->action != b->action ? a->action < b->action : a->key < b->key;
    });
    p.new_chunks.assign(p.chunks.begin(), p.chunks.end() - 1);
    uint64_t va = p.virtual_size;
    auto file_of = [&](uint64_t v) { return p.file_size + (v - p.virtual_size); };
    for (Item* it : items) {
        const uint64_t aligned = (va + it->align - 1) / it->align * it->align;
        if (aligned != va) {  // a gap of zeros, so the texture starts on its tile size
            p.new_chunks.push_back(chunk_word(file_of(va), va));
            va = aligned;
        }
        uint32_t idx = 0;
        if (it->action == kReplace) {
            auto at = std::lower_bound(p.keys.begin(), p.keys.begin() + n, it->key);
            if (at == p.keys.begin() + n || *at != it->key) {
                out(fmt("  %s: the key %016llX is not in this pool; skipped", narrow(it->file).c_str(), (unsigned long long)it->key));
                continue;
            }
            idx = uint32_t(at - p.keys.begin());
            if (std::memcmp(&p.records[size_t(idx) * 16], it->record, 8) != 0)
                out(fmt("  %s: note: its size or format differs from the game's texture; using the file's", narrow(it->file).c_str()));
            ++p.replaced;
        } else {
            if (it->key <= p.keys.back()) {
                out(fmt("  %s: the new key %016llX does not sort after the pool's last key; skipped (remake it with dgtex.py)",
                        narrow(it->file).c_str(), (unsigned long long)it->key));
                continue;
            }
            idx = uint32_t(p.keys.size());
            p.keys.push_back(it->key);
            p.records.resize(p.records.size() + 16);
            ++p.added;
        }
        uint8_t rec[16];
        std::memcpy(rec, it->record, 16);
        uint32_t c = 0;
        std::memcpy(&c, rec + 8, 4);
        c = (c & ~0x1FFFFFu) | uint32_t(va / 4096);
        std::memcpy(rec + 8, &c, 4);
        std::memcpy(&p.records[size_t(idx) * 16], rec, 16);
        if (p.region.size() < va - p.virtual_size) p.region.resize(size_t(va - p.virtual_size));
        p.spans.push_back({uint64_t(p.region.size()), uint64_t(it->data.size()), it->key});
        p.region.insert(p.region.end(), it->data.begin(), it->data.end());
        out(fmt("  %s %016llX (texture %u) from %s: %zu bytes at address 0x%llX", it->action == kReplace ? "replacing" : "adding",
                (unsigned long long)it->key, idx, narrow(it->file).c_str(), it->data.size(), (unsigned long long)va));
        for (uint32_t s : it->pieces) {
            p.new_chunks.push_back(chunk_word(file_of(va), va));
            va += s;
        }
    }
    if (p.replaced + p.added == 0) return "nothing to do";
    if (va / 4096 > 0x1FFFFF || file_of(va) / 256 > 0x3FFFFFF) return "the new data does not fit in the pool's address space";
    p.new_virtual_size = va;
    p.region.resize(size_t(va - p.virtual_size));  // covers any gap after a skipped file too
    p.new_chunks.push_back(chunk_word(file_of(va), va) | (end & ~((1ull << 52) - 1)) | (end & (15ull << 26)));
    const uint32_t count = n + p.added, rb = record_bytes + kRecordBytesPerAdd * p.added;
    std::memcpy(p.header + 8, &count, 4);
    std::memcpy(p.header + 12, &rb, 4);
    out(fmt("  pool ready: %u replaced, %u added, %zu bytes of new data, chunk table %u -> %zu words", p.replaced, p.added,
            p.region.size(), p.chunk_count, p.new_chunks.size()));
    return {};
}

std::string prepare() {
    namespace fs = std::filesystem;
    std::error_code ec;
    HMODULE self = nullptr;
    wchar_t me[MAX_PATH] = L"";
    if (GetModuleHandleExW(GET_MODULE_HANDLE_EX_FLAG_FROM_ADDRESS | GET_MODULE_HANDLE_EX_FLAG_UNCHANGED_REFCOUNT,
                           reinterpret_cast<LPCWSTR>(&prepare), &self))
        GetModuleFileNameW(self, me, MAX_PATH);
    const fs::path folder = fs::path(me).parent_path() / L"texswap";
    const fs::path guess = fs::path(me).parent_path().parent_path().parent_path() / L"game";
    const fs::path root = fs::is_directory(guess / L"data" / L"ttdb", ec) ? guess : fs::path(kGameFolderFallback);
    out("game folder: " + narrow(root.wstring()) + "; texture files in " + narrow(folder.wstring()));

    std::vector<fs::path> files;
    for (fs::directory_iterator it(folder, ec), e; !ec && it != e; it.increment(ec))
        if (it->is_regular_file(ec) && _wcsicmp(it->path().extension().c_str(), L".dgtex") == 0) files.push_back(it->path());
    std::sort(files.begin(), files.end());
    static std::vector<Item> items;
    items.reserve(files.size());
    for (const auto& f : files) {
        Item it;
        if (const std::string why = load_item(f, it); !why.empty()) {
            out(narrow(f.filename().wstring()) + ": " + why + "; skipped");
            continue;
        }
        // The same texture twice: the file later in name order wins.
        for (auto& o : items)
            if (o.key == it.key && _wcsicmp(o.pool.c_str(), it.pool.c_str()) == 0 && o.action) {
                out(fmt("%s and %s both change %016llX; using %s", narrow(o.file).c_str(), narrow(it.file).c_str(),
                        (unsigned long long)it.key, narrow(it.file).c_str()));
                o.action = 0;
            }
        items.push_back(std::move(it));
    }
    std::vector<std::wstring> pools;
    for (const auto& it : items)
        if (it.action && std::find_if(pools.begin(), pools.end(), [&](const std::wstring& s) { return _wcsicmp(s.c_str(), it.pool.c_str()) == 0; }) == pools.end())
            pools.push_back(it.pool);
    if (pools.empty()) return "no texture files";
    for (const auto& rel : pools) {
        auto plan = std::make_unique<PoolPlan>();
        plan->rel = rel;
        plan->in_pack = _wcsnicmp(rel.c_str(), L"pack\\", 5) == 0;
        std::vector<Item*> mine;
        for (auto& it : items)
            if (it.action && _wcsicmp(it.pool.c_str(), rel.c_str()) == 0) mine.push_back(&it);
        out(narrow(rel) + ":");
        if (const std::string why = plan_pool(root, *plan, mine); !why.empty()) {
            out("  NOT changing this pool: " + why);
            continue;
        }
        g_pools.push_back(std::move(plan));
    }
    for (auto& it : items) std::vector<uint8_t>().swap(it.data);  // copied into the pools' regions
    return g_pools.empty() ? "no pool could be changed" : std::string();
}

// ---- DirectStorage ------------------------------------------------------------------------------
struct DsRequest {
    uint64_t options;
    void* destination;
    uint64_t page_offset;
    uint32_t destination_size;
    uint32_t pad0;
    const void* source;
    uint64_t offset;
    uint32_t source_size;
    uint32_t intermediate_size;
    uint64_t tag;
    const char* name;
};
static_assert(sizeof(DsRequest) == 0x48, "DirectStorage request layout");
struct DsQueueDesc {
    uint64_t source_type;
    uint16_t capacity;
    int8_t priority;
    const char* name;
    uint64_t unknown;
};
using GetFactoryFn = HRESULT (*)(const GUID*, void**);
using OpenFileFn = HRESULT (*)(void*, const wchar_t*, const GUID*, void**);
using CreateQueueFn = HRESULT (*)(void*, const DsQueueDesc*, const GUID*, void**);
using EnqueueFn = void (*)(void*, const DsRequest*);

std::atomic<OpenFileFn> g_open_file{nullptr};
std::atomic<EnqueueFn> g_enqueue{nullptr};
void** g_open_file_slot = nullptr;
void** g_enqueue_slot = nullptr;
std::mutex g_swap_mx;
void swap_tables();

bool ends_with(const wchar_t* path, const std::wstring& tail) {
    const size_t n = std::wcslen(path), m = tail.size();
    return n > m && path[n - m - 1] == L'\\' && _wcsicmp(path + n - m, tail.c_str()) == 0;
}

HRESULT ds_open_file(void* factory, const wchar_t* path, const GUID* iid, void** obj) {
    const HRESULT hr = g_open_file.load()(factory, path, iid, obj);
    if (SUCCEEDED(hr) && path && obj && *obj)
        for (auto& p : g_pools)
            if (ends_with(path, p->rel) && (p->in_pack || !std::wcsstr(path, L"\\pack\\"))) {
                p->file_obj = *obj;
                out(fmt("the game opened %s", narrow(path).c_str()), false);
            }
    return hr;
}

void serve(void* queue, const DsRequest* r, const void* bytes, uint32_t size) {
    DsRequest mine = *r;
    mine.options = (r->options & ~kZlib) | kMemorySource;
    mine.source = bytes;
    mine.offset = 0;
    mine.source_size = size;
    mine.intermediate_size = 0;
    g_enqueue.load()(queue, &mine);
}

void ds_enqueue(void* queue, const DsRequest* r) {
    if (r && r->source && !(r->options & kMemorySource))
        for (auto& pp : g_pools) {
            PoolPlan& p = *pp;
            if (r->source != p.file_obj.load()) continue;
            const uint64_t n1 = p.keys.size(), records_at = p.etpf + 16, keys_at = records_at + n1 * 16;
            if (r->offset == p.etpf && r->destination_size == 16) {
                // The game has its chunk table and is about to read the index: swap in the longer table now.
                if (!p.swapped.load()) {
                    std::lock_guard<std::mutex> lk(g_swap_mx);
                    if (!p.swapped.load()) swap_tables();
                }
                serve(queue, r, p.header, 16);
                return;
            }
            if (r->offset == records_at && r->destination_size == n1 * 16) {
                serve(queue, r, p.records.data(), uint32_t(n1 * 16));
                out(fmt("served the texture records of %s", narrow(p.rel).c_str()), false);
                return;
            }
            if (r->offset == keys_at && r->destination_size == n1 * 8) {
                serve(queue, r, p.keys.data(), uint32_t(n1 * 8));
                p.keys_served = GetTickCount64();
                out(fmt("served the keys of %s", narrow(p.rel).c_str()), false);
                return;
            }
            if (r->offset >= p.file_size && r->offset < p.file_size + p.region.size()) {
                const uint64_t at = r->offset - p.file_size;
                if (!(r->options & kZlib) && r->source_size == r->destination_size && at + r->destination_size <= p.region.size()) {
                    if (p.reads.fetch_add(1) == 0) out("the game read new texture data from " + narrow(p.rel));
                    static std::atomic<int> logged{0};
                    if (logged.fetch_add(1) < 2000) {
                        uint64_t key = 0, part = 0;
                        for (const auto& sp : p.spans)
                            if (at >= sp.at && at < sp.at + sp.size) key = sp.key, part = at - sp.at;
                        out(fmt("read %016llX: bytes %llu-%llu of its data", (unsigned long long)key, (unsigned long long)part,
                                (unsigned long long)(part + r->destination_size)), false);
                    }
                    serve(queue, r, p.region.data() + at, r->destination_size);
                    return;
                }
                out(fmt("a read of new data this plugin cannot answer: %s offset 0x%llX, %u -> %u bytes, options 0x%llX", narrow(p.rel).c_str(),
                        (unsigned long long)r->offset, r->source_size, r->destination_size, (unsigned long long)r->options));
            }
            break;
        }
    g_enqueue.load()(queue, r);
}

HRESULT seh_get_factory(GetFactoryFn fn, void** o) {
    __try {
        return fn(&kFactoryIid, o);
    } __except (EXCEPTION_EXECUTE_HANDLER) {
        return E_FAIL;
    }
}
HRESULT seh_create_queue(CreateQueueFn fn, void* factory, const DsQueueDesc* desc, void** o) {
    __try {
        return fn(factory, desc, nullptr, o);
    } __except (EXCEPTION_EXECUTE_HANDLER) {
        return E_FAIL;
    }
}

bool patch_slot(void** slot, void* fn, void** old) {
    DWORD prot = 0;
    if (!VirtualProtect(slot, sizeof(void*), PAGE_READWRITE, &prot)) return false;
    *old = InterlockedExchangePointer(slot, fn);
    DWORD ignored = 0;
    VirtualProtect(slot, sizeof(void*), prot, &ignored);
    FlushInstructionCache(GetCurrentProcess(), slot, sizeof(void*));
    return true;
}

std::string install_ds_hooks() {
    auto** const iat = reinterpret_cast<void**>(g_game + kGetFactoryIatRva);
    if (!readable_ptr(iat, sizeof(void*), false)) return "the game's DirectStorage import is not readable";
    auto* const get_factory = reinterpret_cast<GetFactoryFn>(*iat);
    if (!readable_ptr(reinterpret_cast<void*>(get_factory), 1, true)) return "DirectStorage is not set up yet";
    void* factory = nullptr;
    if (FAILED(seh_get_factory(get_factory, &factory)) || !readable_ptr(factory, sizeof(void*), false))
        return "DirectStorage did not hand out its factory";
    auto** const fm = *static_cast<void***>(factory);
    if (!readable_ptr(fm, sizeof(void*) * (kCreateQueueSlot + 1), false)) return "DirectStorage's factory looks different";
    const DsQueueDesc desc{0, 16, 0, "texswap", 1};
    void* queue = nullptr;
    auto* const create_queue = reinterpret_cast<CreateQueueFn>(fm[kCreateQueueSlot]);
    if (!readable_ptr(reinterpret_cast<void*>(create_queue), 1, true) || FAILED(seh_create_queue(create_queue, factory, &desc, &queue)) ||
        !readable_ptr(queue, sizeof(void*), false))
        return "DirectStorage did not make a queue";
    auto** const qm = *static_cast<void***>(queue);
    if (!readable_ptr(qm, sizeof(void*) * (kEnqueueSlot + 1), false) || !readable_ptr(qm[kEnqueueSlot], 1, true) ||
        !readable_ptr(fm[kOpenFileSlot], 1, true))
        return "DirectStorage's queue looks different";
    g_enqueue = reinterpret_cast<EnqueueFn>(qm[kEnqueueSlot]);
    g_open_file = reinterpret_cast<OpenFileFn>(fm[kOpenFileSlot]);
    void* old = nullptr;
    if (!patch_slot(&fm[kOpenFileSlot], reinterpret_cast<void*>(&ds_open_file), &old)) return "cannot change DirectStorage's file method";
    g_open_file_slot = &fm[kOpenFileSlot];
    if (!patch_slot(&qm[kEnqueueSlot], reinterpret_cast<void*>(&ds_enqueue), &old)) {
        patch_slot(g_open_file_slot, reinterpret_cast<void*>(g_open_file.load()), &old);
        g_open_file_slot = nullptr;
        return "cannot change DirectStorage's queue method";
    }
    g_enqueue_slot = &qm[kEnqueueSlot];
    return {};
}

void remove_ds_hooks() {
    void* old = nullptr;
    if (g_enqueue_slot && *g_enqueue_slot == reinterpret_cast<void*>(&ds_enqueue))
        patch_slot(g_enqueue_slot, reinterpret_cast<void*>(g_enqueue.load()), &old);
    if (g_open_file_slot && *g_open_file_slot == reinterpret_cast<void*>(&ds_open_file))
        patch_slot(g_open_file_slot, reinterpret_cast<void*>(g_open_file.load()), &old);
    g_enqueue_slot = g_open_file_slot = nullptr;
}

// ---- the longer chunk tables ---------------------------------------------------------------------
// The game keeps, per pool: [DirectStorage file object][address-space size][..][..][chunk table][u32 count].
// One pass over the game's private memory looks for every pool that is open and not swapped yet.
bool swap_one(PoolPlan& p, uint8_t* rec) {
    const uint64_t table = word_at(rec + 32), count = word_at(rec + 40);
    if (uint32_t(count) != p.chunk_count || !readable_ptr(reinterpret_cast<void*>(table), size_t(p.chunk_count) * 8, false)) return false;
    for (uint32_t k : {0u, 1u, p.chunk_count / 2, p.chunk_count - 1})
        if (word_at(reinterpret_cast<const uint8_t*>(table) + size_t(k) * 8) != p.chunks[k]) return false;
    const size_t words = p.new_chunks.size();
    p.new_table = static_cast<uint64_t*>(VirtualAlloc(nullptr, words * 8, MEM_COMMIT | MEM_RESERVE, PAGE_READWRITE));  // kept for good
    if (!p.new_table) return false;
    std::memcpy(p.new_table, p.new_chunks.data(), words * 8);
    InterlockedExchange64(reinterpret_cast<volatile LONG64*>(rec + 32), LONG64(reinterpret_cast<uint64_t>(p.new_table)));
    InterlockedExchange(reinterpret_cast<volatile LONG*>(rec + 40), LONG(words));
    if (word_at(rec + 8) == p.virtual_size) InterlockedExchange64(reinterpret_cast<volatile LONG64*>(rec + 8), LONG64(p.new_virtual_size));
    out("swapped the chunk table of " + narrow(p.rel));
    return true;
}

void swap_tables() {
    std::vector<PoolPlan*> want;
    for (auto& p : g_pools)
        if (!p->swapped.load() && p->file_obj.load()) want.push_back(p.get());
    if (want.empty()) return;
    const ULONGLONG t = GetTickCount64();
    constexpr size_t kWindow = 1 << 20;
    static std::vector<uint8_t> buf(kWindow);
    uintptr_t cursor = 0x10000;
    MEMORY_BASIC_INFORMATION mbi{};
    size_t left = want.size();
    while (left && !g_stop.load() && VirtualQuery(reinterpret_cast<void*>(cursor), &mbi, sizeof(mbi))) {
        const uintptr_t base = reinterpret_cast<uintptr_t>(mbi.BaseAddress), end = base + mbi.RegionSize;
        if (end <= cursor) break;
        cursor = end;
        if (mbi.State != MEM_COMMIT || mbi.Type != MEM_PRIVATE || (mbi.Protect & 0xFF) != PAGE_READWRITE ||
            (mbi.Protect & (PAGE_GUARD | PAGE_WRITECOMBINE | PAGE_NOCACHE)))
            continue;
        for (uintptr_t at = base; at < end && left; at += kWindow) {
            const size_t n = size_t(std::min<uintptr_t>(kWindow, end - at));
            if (reinterpret_cast<const uint8_t*>(at) == buf.data() || !safe_copy(buf.data(), reinterpret_cast<void*>(at), n)) continue;
            for (size_t i = 0; i + 48 <= n; i += 8) {
                uint64_t v;
                std::memcpy(&v, buf.data() + i, 8);
                for (PoolPlan* p : want)
                    if (!p->swapped.load() && v == reinterpret_cast<uint64_t>(p->file_obj.load()) &&
                        swap_one(*p, reinterpret_cast<uint8_t*>(at + i))) {
                        p->swapped = true;
                        --left;
                    }
            }
        }
    }
    out(fmt("looked for %zu pool record(s) in %.1f s; %zu not found yet", want.size(), (GetTickCount64() - t) / 1000.0, left), left != 0);
}

// ---- code dumps for reading the game's functions (read only) -------------------------------------
std::filesystem::path g_folder;
FILETIME g_dump_seen{};

void poll_dump() {
    const auto req = g_folder / L"dump.txt";
    WIN32_FILE_ATTRIBUTE_DATA a{};
    if (!GetFileAttributesExW(req.c_str(), GetFileExInfoStandard, &a)) return;
    if (CompareFileTime(&a.ftLastWriteTime, &g_dump_seen) == 0) return;
    g_dump_seen = a.ftLastWriteTime;
    std::vector<uint8_t> text;
    if (!read_file(req, text)) return;
    std::string outtxt = fmt("game image at %p\r\n", reinterpret_cast<void*>(g_game));
    std::string t(text.begin(), text.end());
    size_t at = 0;
    while (at < t.size()) {
        size_t e = t.find('\n', at);
        if (e == std::string::npos) e = t.size();
        const std::string line = t.substr(at, e - at);
        at = e + 1;
        unsigned long long rva = 0, len = 0;
        if (std::sscanf(line.c_str(), "%llx %llx", &rva, &len) != 2 || len == 0 || len > 0x4000) continue;
        std::vector<uint8_t> buf(size_t(len), 0);
        const bool ok = safe_copy(buf.data(), reinterpret_cast<const void*>(g_game + rva), size_t(len));
        outtxt += fmt("RVA %llX %llX %s\r\n", rva, len, ok ? "ok" : "UNREADABLE");
        if (!ok) continue;
        for (size_t i = 0; i < buf.size(); i += 32) {
            std::string row;
            for (size_t j = i; j < std::min(buf.size(), i + 32); ++j) row += fmt("%02x", buf[j]);
            outtxt += row + "\r\n";
        }
    }
    const auto outp = g_folder / L"dump_out.txt";
    HANDLE h = CreateFileW(outp.c_str(), GENERIC_WRITE, FILE_SHARE_READ, nullptr, CREATE_ALWAYS, FILE_ATTRIBUTE_NORMAL, nullptr);
    if (h != INVALID_HANDLE_VALUE) {
        DWORD w = 0;
        WriteFile(h, outtxt.data(), DWORD(outtxt.size()), &w, nullptr);
        CloseHandle(h);
    }
    out("wrote dump_out.txt for dump.txt", false);
}

void worker() {
    SetThreadPriority(GetCurrentThread(), THREAD_PRIORITY_BELOW_NORMAL);
    std::string error = "not tried";
    for (int tries = 0; !g_stop.load() && tries < 120; ++tries) {
        error = install_ds_hooks();
        if (error.empty()) break;
        for (int i = 0; i < 10 && !g_stop.load(); ++i) std::this_thread::sleep_for(std::chrono::milliseconds(100));
    }
    out(error.empty() ? fmt("watching DirectStorage from %.1f s", secs()) : "NOT working: " + error);
    if (!error.empty()) return;
    int retries = 0;
    ULONGLONG last_report = GetTickCount64();
    while (!g_stop.load()) {
        std::this_thread::sleep_for(std::chrono::milliseconds(250));
        poll_dump();
        // A pool whose index was served but whose table was not found at that moment: try again.
        bool pending = false;
        for (auto& p : g_pools)
            if (!p->swapped.load() && p->keys_served.load() && GetTickCount64() - p->keys_served.load() >= 1000) pending = true;
        if (pending && retries < 30) {
            ++retries;
            {
                std::lock_guard<std::mutex> lk(g_swap_mx);
                swap_tables();
            }
            for (int i = 0; i < 20 && !g_stop.load(); ++i) std::this_thread::sleep_for(std::chrono::milliseconds(100));
        }
        if (GetTickCount64() - last_report >= 120000) {
            last_report = GetTickCount64();
            std::string s = "status:";
            for (auto& p : g_pools)
                s += fmt(" [%s: index %s, table %s, %d reads]", narrow(p->rel).c_str(), p->keys_served.load() ? "served" : "not read yet",
                         p->swapped.load() ? "swapped" : "NOT swapped", p->reads.load());
            out(s, false);
        }
    }
}

void VISE_CALL on_tick(void*, double) {
    std::deque<std::string> lines;
    {
        std::lock_guard<std::mutex> lk(g_out_mx);
        for (int i = 0; i < 12 && !g_vise_lines.empty(); ++i) {
            lines.push_back(std::move(g_vise_lines.front()));
            g_vise_lines.pop_front();
        }
    }
    for (const auto& l : lines) vise::Host(g_host_api).log(VISE_LOG_INFO, "[texswap] " + l);
}

}  // namespace

VISE_PLUGIN_ENTRY(const vise_host_api_v1* host_api, vise_plugin_info_v1* info) {
    const vise::Host api(host_api);
    if (const auto st = api.check(); st != VISE_OK) return st;
    if (g_host_api != nullptr) return VISE_ERR_ALREADY_REGISTERED;
    if (const auto st = vise::fill_info(info, "texswap", kVersion, "extralifemike"); st != VISE_OK) return st;
    g_host_api = host_api;
    if (const auto st = api.register_tick(&on_tick, nullptr, &g_tick); st != VISE_OK) {
        api.log(VISE_LOG_ERROR, "[texswap] could not register a tick; not loading");
        g_host_api = nullptr;
        return st;
    }
    g_t0 = GetTickCount64();
    {
        HMODULE self = nullptr;
        wchar_t me[MAX_PATH] = L"";
        if (GetModuleHandleExW(GET_MODULE_HANDLE_EX_FLAG_FROM_ADDRESS | GET_MODULE_HANDLE_EX_FLAG_UNCHANGED_REFCOUNT,
                               reinterpret_cast<LPCWSTR>(&on_tick), &self))
            GetModuleFileNameW(self, me, MAX_PATH);
        g_folder = std::filesystem::path(me).parent_path() / L"texswap";
        const std::filesystem::path log = g_folder / L"texswap.log";
        g_file = CreateFileW(log.c_str(), GENERIC_WRITE, FILE_SHARE_READ, nullptr, CREATE_ALWAYS, FILE_ATTRIBUTE_NORMAL, nullptr);
    }
    out(std::string("texswap v") + kVersion + " loaded");
    g_game = game_base();
    if (!g_game) {
        out("GTA VI 1.0.2.1 was not found in memory; doing nothing");
        return VISE_OK;
    }
    if (const std::string why = prepare(); !why.empty()) {
        out("doing nothing: " + why);
        return VISE_OK;
    }
    g_stop = false;
    g_thread = std::thread(worker);
    return VISE_OK;
}

VISE_PLUGIN_SHUTDOWN(const vise_host_api_v1* host_api) {
    if (g_host_api == nullptr || host_api != g_host_api) return;
    g_stop = true;
    if (g_thread.joinable()) g_thread.join();
    remove_ds_hooks();
    (void)vise::Host(host_api).unregister_tick(g_tick);
    {
        std::lock_guard<std::mutex> lk(g_out_mx);
        if (g_file != INVALID_HANDLE_VALUE) CloseHandle(g_file), g_file = INVALID_HANDLE_VALUE;
    }
    g_host_api = nullptr;
}
