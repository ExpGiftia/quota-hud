#include "quota.h"
#include <winhttp.h>
#include <wincrypt.h>
#include <float.h>
#include <stddef.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <wchar.h>

static wchar_t data_dir[MAX_PATH], ini[MAX_PATH], cache[MAX_PATH], history[MAX_PATH];

BOOL data_init(void)
{
    DWORD n = GetModuleFileNameW(NULL, data_dir, ARRAYSIZE(data_dir));
    if (!n || n >= ARRAYSIZE(data_dir) || !wcsrchr(data_dir, L'\\')) return FALSE;
    *wcsrchr(data_dir, L'\\') = 0;
    if (wcscat_s(data_dir, ARRAYSIZE(data_dir), L"\\data")) return FALSE;
    if (!CreateDirectoryW(data_dir, NULL) && GetLastError() != ERROR_ALREADY_EXISTS) return FALSE;
    return swprintf_s(ini, ARRAYSIZE(ini), L"%ls\\config.ini", data_dir) >= 0 &&
           swprintf_s(cache, ARRAYSIZE(cache), L"%ls\\snapshot.bin", data_dir) >= 0 &&
           swprintf_s(history, ARRAYSIZE(history), L"%ls\\daily-balance.txt", data_dir) >= 0;
}

static void read_setting(const wchar_t *key, const wchar_t *fallback, wchar_t *out, DWORD size)
{
    GetPrivateProfileStringW(L"QuotaHUD", key, fallback, out, size, ini);
}

static int read_int(const wchar_t *key, int fallback)
{
    return (int)GetPrivateProfileIntW(L"QuotaHUD", key, fallback, ini);
}

void config_load(Config *cfg)
{
    wchar_t value[64];
    memset(cfg, 0, sizeof(*cfg));
    read_setting(L"deepseek_key", L"", cfg->deepseek, ARRAYSIZE(cfg->deepseek));
    read_setting(L"codex_access_token", L"", cfg->access, ARRAYSIZE(cfg->access));
    read_setting(L"codex_account_id", L"", cfg->account, ARRAYSIZE(cfg->account));
    read_setting(L"openai_admin_key", L"", cfg->admin, ARRAYSIZE(cfg->admin));
    read_setting(L"hotkey", L"Ctrl+Alt+Q", cfg->hotkey, ARRAYSIZE(cfg->hotkey));
    read_setting(L"monthly_budget", L"20", value, ARRAYSIZE(value));
    cfg->budget = wcstod(value, NULL);
    cfg->interval = read_int(L"interval", 300);
    if (cfg->interval < 30 || cfg->interval > 86400) cfg->interval = 300;
    cfg->x = read_int(L"x", 0);
    cfg->y = read_int(L"y", 0);
    cfg->placed = read_int(L"placed", FALSE);
    cfg->topmost = read_int(L"topmost", TRUE);
    cfg->fullscreen = read_int(L"fullscreen", TRUE);
    cfg->adaptive = read_int(L"adaptive", TRUE);
    cfg->collapsed = read_int(L"collapsed", FALSE);
    cfg->autostart = read_int(L"autostart", FALSE);
}

static BOOL write_int(const wchar_t *path, const wchar_t *key, int value)
{
    wchar_t text[32];
    swprintf_s(text, ARRAYSIZE(text), L"%d", value);
    return WritePrivateProfileStringW(L"QuotaHUD", key, text, path);
}

BOOL config_save(const Config *cfg)
{
    wchar_t temp[MAX_PATH], budget[64];
    const wchar_t bom = 0xfeff;
    DWORD written;
    if (swprintf_s(temp, ARRAYSIZE(temp), L"%ls.tmp", ini) < 0) return FALSE;
    HANDLE file = CreateFileW(temp, GENERIC_WRITE, 0, NULL, CREATE_ALWAYS, FILE_ATTRIBUTE_NORMAL, NULL);
    if (file == INVALID_HANDLE_VALUE) return FALSE;
    BOOL ok = WriteFile(file, &bom, sizeof(bom), &written, NULL) && written == sizeof(bom);
    CloseHandle(file);
    swprintf_s(budget, ARRAYSIZE(budget), L"%.2f", cfg->budget);
    ok = ok &&
         WritePrivateProfileStringW(L"QuotaHUD", L"deepseek_key", cfg->deepseek, temp) &&
         WritePrivateProfileStringW(L"QuotaHUD", L"codex_access_token", cfg->access, temp) &&
         WritePrivateProfileStringW(L"QuotaHUD", L"codex_account_id", cfg->account, temp) &&
         WritePrivateProfileStringW(L"QuotaHUD", L"openai_admin_key", cfg->admin, temp) &&
         WritePrivateProfileStringW(L"QuotaHUD", L"hotkey", cfg->hotkey, temp) &&
         WritePrivateProfileStringW(L"QuotaHUD", L"monthly_budget", budget, temp) &&
         write_int(temp, L"interval", cfg->interval) && write_int(temp, L"x", cfg->x) &&
         write_int(temp, L"y", cfg->y) && write_int(temp, L"placed", cfg->placed) &&
         write_int(temp, L"topmost", cfg->topmost) && write_int(temp, L"fullscreen", cfg->fullscreen) &&
         write_int(temp, L"adaptive", cfg->adaptive) && write_int(temp, L"collapsed", cfg->collapsed) &&
         write_int(temp, L"autostart", cfg->autostart);
    WritePrivateProfileStringW(NULL, NULL, NULL, temp);
    if (ok && MoveFileExW(temp, ini, MOVEFILE_REPLACE_EXISTING | MOVEFILE_WRITE_THROUGH)) return TRUE;
    DeleteFileW(temp);
    return FALSE;
}

BOOL snapshot_load(Snapshot *snapshot)
{
    Snapshot stored = { 0 };
    DWORD version = 0;
    FILE *file;
    if (_wfopen_s(&file, cache, L"rb")) return FALSE;
    BOOL ok = fread(&version, sizeof(version), 1, file) == 1 && version == 1 &&
              fread(&stored, sizeof(stored), 1, file) == 1;
    fclose(file);
    if (ok) *snapshot = stored;
    return ok;
}

void snapshot_save(const Snapshot *snapshot)
{
    wchar_t temp[MAX_PATH];
    FILE *file;
    DWORD version = 1;
    if (swprintf_s(temp, ARRAYSIZE(temp), L"%ls.tmp", cache) < 0 || _wfopen_s(&file, temp, L"wb")) return;
    BOOL ok = fwrite(&version, sizeof(version), 1, file) == 1 &&
              fwrite(snapshot, sizeof(*snapshot), 1, file) == 1;
    if (fclose(file) == 0 && ok && MoveFileExW(temp, cache, MOVEFILE_REPLACE_EXISTING)) return;
    DeleteFileW(temp);
}

typedef struct { const char *start, *end; int next; } Token;
typedef struct { const char *cursor; Token *tokens; int count, capacity; } Json;

static BOOL space(char c)
{
    return c == ' ' || c == '\t' || c == '\r' || c == '\n';
}

static void skip_space(Json *j)
{
    while (space(*j->cursor)) ++j->cursor;
}

static BOOL value(Json *j, int depth)
{
    skip_space(j);
    if (!*j->cursor || depth > 64 || j->count >= 262144) return FALSE;
    if (j->count == j->capacity) {
        int capacity = j->capacity ? j->capacity * 2 : 64;
        Token *tokens = realloc(j->tokens, capacity * sizeof(*tokens));
        if (!tokens) return FALSE;
        j->tokens = tokens;
        j->capacity = capacity;
    }
    int id = j->count++;
    j->tokens[id].start = j->cursor;
    char type = *j->cursor;
    if (type == '"' ) {
        ++j->cursor;
        while (*j->cursor && *j->cursor != '"') {
            if (*j->cursor == '\\' && !*++j->cursor) return FALSE;
            ++j->cursor;
        }
        if (*j->cursor++ != '"') return FALSE;
    } else if (type == '{' || type == '[') {
        char close = type == '{' ? '}' : ']';
        ++j->cursor;
        skip_space(j);
        if (*j->cursor != close) {
            for (;;) {
                if (type == '{') {
                    if (*j->cursor != '"' || !value(j, depth + 1)) return FALSE;
                    skip_space(j);
                    if (*j->cursor++ != ':') return FALSE;
                }
                if (!value(j, depth + 1)) return FALSE;
                skip_space(j);
                if (*j->cursor != ',') break;
                ++j->cursor;
                skip_space(j);
            }
        }
        if (*j->cursor++ != close) return FALSE;
    } else {
        while (*j->cursor && !space(*j->cursor) && !strchr(",]}", *j->cursor)) ++j->cursor;
        if (j->cursor == j->tokens[id].start) return FALSE;
    }
    j->tokens[id].end = j->cursor;
    j->tokens[id].next = j->count;
    return TRUE;
}

static BOOL parse(Json *j, const char *text)
{
    *j = (Json){ .cursor = text };
    BOOL ok = text && value(j, 0);
    if (ok) skip_space(j);
    if (ok && !*j->cursor) return TRUE;
    free(j->tokens);
    j->tokens = NULL;
    return FALSE;
}

static BOOL kind(const Json *j, int id, char type)
{
    return id >= 0 && *j->tokens[id].start == type;
}

static BOOL matches(const Token *token, const char *name)
{
    size_t n = strlen(name);
    return token->end - token->start == (ptrdiff_t)n + 2 &&
           !memcmp(token->start + 1, name, n);
}

static int field(const Json *j, int id, const char *name)
{
    if (!kind(j, id, '{')) return -1;
    for (int key = id + 1; key < j->tokens[id].next; key = j->tokens[key + 1].next) {
        if (matches(&j->tokens[key], name)) return key + 1;
    }
    return -1;
}

static BOOL string(const Json *j, int id, wchar_t *out, int size)
{
    out[0] = 0;
    if (!kind(j, id, '"')) return FALSE;
    const Token *token = &j->tokens[id];
    int length = (int)(token->end - token->start - 2);
    if (length == 0) return TRUE;
    int count = MultiByteToWideChar(CP_UTF8, MB_ERR_INVALID_CHARS, token->start + 1, length, out, size - 1);
    if (!count) return FALSE;
    out[count] = 0;
    return TRUE;
}

static BOOL number(const Json *j, int id, double *out)
{
    if (id < 0) return FALSE;
    const Token *token = &j->tokens[id];
    BOOL quoted = kind(j, id, '"');
    const char *start = token->start + quoted;
    char *end;
    double n = strtod(start, &end);
    if (end == start || end != token->end - quoted || !_finite(n)) return FALSE;
    *out = n;
    return TRUE;
}

BOOL parse_balance(const char *text, Snapshot *s)
{
    Json j;
    if (!parse(&j, text)) return FALSE;
    int infos = field(&j, 0, "balance_infos");
    BOOL ok = FALSE;
    if (kind(&j, infos, '[')) {
        for (int i = infos + 1; i < j.tokens[infos].next; i = j.tokens[i].next) {
            wchar_t currency[8];
            double balance;
            if (!number(&j, field(&j, i, "total_balance"), &balance)) continue;
            string(&j, field(&j, i, "currency"), currency, ARRAYSIZE(currency));
            if (!ok || !wcscmp(currency, L"CNY")) {
                s->balance = balance;
                wcscpy_s(s->currency, ARRAYSIZE(s->currency), *currency ? currency : L"CNY");
                ok = TRUE;
            }
            if (!wcscmp(currency, L"CNY")) break;
        }
    }
    free(j.tokens);
    return ok;
}

double remaining_fraction(double balance, double reference)
{
    if (!_finite(balance) || !_finite(reference) || reference <= 0) return -1;
    if (balance <= 0) return 0;
    return balance >= reference ? 1 : balance / reference;
}

void update_balance_baseline(BalanceBaseline *baseline, const Snapshot *latest)
{
    if (!latest->balance_ok || !_finite(latest->balance)) return;
    if (wcscmp(baseline->currency, latest->currency)) {
        baseline->balance = 0;
        baseline->last_balance = 0;
        wcscpy_s(baseline->currency, ARRAYSIZE(baseline->currency), latest->currency);
    }
    if (latest->balance > 0 && latest->balance > baseline->last_balance) baseline->balance = latest->balance;
    baseline->last_balance = latest->balance;
}

double session_balance_fraction(const BalanceBaseline *baseline, const Snapshot *latest)
{
    if (!latest->balance_ok || wcscmp(baseline->currency, latest->currency)) return -1;
    return remaining_fraction(latest->balance, baseline->balance);
}

static BOOL first_number(const Json *j, int id, const char *const *keys, int count, double *out)
{
    for (int i = 0; i < count; ++i) {
        if (number(j, field(j, id, keys[i]), out)) return TRUE;
    }
    return FALSE;
}

static void read_limit(const Json *j, int id, const char *const *keys, int count, Limit *limit)
{
    static const char *used[] = { "used_percent", "used_pct", "usedPercentage", "usage_percent" };
    static const char *reset[] = { "reset_at", "resets_at", "reset_time", "resetsAt" };
    for (int i = 0; i < count; ++i) {
        int block = field(j, id, keys[i]);
        double n;
        if (!first_number(j, block, used, ARRAYSIZE(used), &n)) continue;
        limit->available = TRUE;
        limit->used = max(0.0, min(100.0, n));
        if (first_number(j, block, reset, ARRAYSIZE(reset), &n) && n > 0 && n < 1e12) {
            limit->reset = (time_t)n;
        } else if (number(j, field(j, block, "resets_in_seconds"), &n) && n > 0 && n < 1e10) {
            limit->reset = time(NULL) + (time_t)n;
        }
        return;
    }
}

BOOL parse_allowance(const char *text, Snapshot *s)
{
    static const char *primary[] = { "primary", "primary_window", "primaryWindow" };
    static const char *secondary[] = { "secondary", "secondary_window", "secondaryWindow" };
    static const char *plans[] = { "plan_type", "plan", "planType" };
    Json j;
    if (!parse(&j, text)) return FALSE;
    for (int i = 0; i < j.count; ++i) {
        if (!kind(&j, i, '{')) continue;
        if (!s->short_limit.available) read_limit(&j, i, primary, ARRAYSIZE(primary), &s->short_limit);
        if (!s->weekly.available) read_limit(&j, i, secondary, ARRAYSIZE(secondary), &s->weekly);
        for (int k = 0; k < ARRAYSIZE(plans) && !*s->plan; ++k) {
            string(&j, field(&j, i, plans[k]), s->plan, ARRAYSIZE(s->plan));
        }
        int credits = field(&j, i, "credits");
        double balance;
        if (!*s->credits && kind(&j, credits, '{')) {
            if (kind(&j, field(&j, credits, "unlimited"), 't')) wcscpy_s(s->credits, ARRAYSIZE(s->credits), L"无限");
            else if (number(&j, field(&j, credits, "balance"), &balance)) {
                swprintf_s(s->credits, ARRAYSIZE(s->credits), L"%.0f", balance);
            }
        }
    }
    free(j.tokens);
    return s->short_limit.available || s->weekly.available;
}

BOOL parse_costs(const char *text, double *total)
{
    Json j;
    if (!parse(&j, text)) return FALSE;
    int data = field(&j, 0, "data");
    *total = 0;
    BOOL ok = kind(&j, data, '[');
    if (ok) {
        for (int i = data + 1; i < j.tokens[data].next; i = j.tokens[i].next) {
            int results = field(&j, i, "results");
            if (!kind(&j, results, '[')) continue;
            for (int k = results + 1; k < j.tokens[results].next; k = j.tokens[k].next) {
                double n;
                if (number(&j, field(&j, field(&j, k, "amount"), "value"), &n)) *total += n;
            }
        }
    }
    free(j.tokens);
    return ok;
}

static char *read_file(const wchar_t *path)
{
    FILE *file;
    if (_wfopen_s(&file, path, L"rb")) return NULL;
    fseek(file, 0, SEEK_END);
    long n = ftell(file);
    rewind(file);
    char *text = n >= 0 && n <= 4 * 1024 * 1024 ? malloc((size_t)n + 1) : NULL;
    if (text) text[fread(text, 1, n, file)] = 0;
    fclose(file);
    return text;
}

static BOOL codex_home(wchar_t *out, DWORD size)
{
    DWORD len = GetEnvironmentVariableW(L"CODEX_HOME", out, size);
    if (len) return len < size;
    len = GetEnvironmentVariableW(L"USERPROFILE", out, size);
    return len && len < size && !wcscat_s(out, size, L"\\.codex");
}

static long long local_tokens(const wchar_t *home)
{
    SYSTEMTIME date;
    wchar_t folder[MAX_PATH], pattern[MAX_PATH], path[MAX_PATH];
    WIN32_FIND_DATAW info;
    long long total = 0;
    GetLocalTime(&date);
    if (swprintf_s(folder, ARRAYSIZE(folder), L"%ls\\sessions\\%04u\\%02u\\%02u",
                   home, date.wYear, date.wMonth, date.wDay) < 0 ||
        swprintf_s(pattern, ARRAYSIZE(pattern), L"%ls\\*.jsonl", folder) < 0) return 0;
    HANDLE files = FindFirstFileW(pattern, &info);
    if (files == INVALID_HANDLE_VALUE) return 0;
    do {
        FILE *file;
        char line[32768];
        double latest = 0;
        if (swprintf_s(path, ARRAYSIZE(path), L"%ls\\%ls", folder, info.cFileName) < 0 ||
            _wfopen_s(&file, path, L"rb")) continue;
        while (fgets(line, sizeof(line), file)) {
            if (!strchr(line, '\n') && !feof(file)) {
                int c;
                do { c = fgetc(file); } while (c != '\n' && c != EOF);
                continue;
            }
            if (!strstr(line, "\"token_count\"")) continue;
            Json j;
            if (!parse(&j, line)) continue;
            int info_id = field(&j, field(&j, 0, "payload"), "info");
            double n;
            if (number(&j, field(&j, field(&j, info_id, "total_token_usage"), "total_tokens"), &n) &&
                n > 0 && n < 1e15) latest = n;
            free(j.tokens);
        }
        fclose(file);
        total += (long long)latest;
    } while (FindNextFileW(files, &info));
    FindClose(files);
    return total;
}

static char *request(const wchar_t *host, const wchar_t *path, const wchar_t *token,
                     const wchar_t *account, const char *payload, DWORD *status)
{
    wchar_t headers[SECRET_SIZE + ACCOUNT_SIZE + 128] = L"Accept: application/json\r\n";
    char *text = NULL;
    *status = 0;
    if ((token && wcspbrk(token, L"\r\n")) || (account && wcspbrk(account, L"\r\n"))) return NULL;
    if (token && *token) {
        wcscat_s(headers, ARRAYSIZE(headers), L"Authorization: Bearer ");
        wcscat_s(headers, ARRAYSIZE(headers), token);
        wcscat_s(headers, ARRAYSIZE(headers), L"\r\n");
    }
    if (account) {
        wcscat_s(headers, ARRAYSIZE(headers), L"originator: codex_cli_rs\r\n");
        if (*account) {
            wcscat_s(headers, ARRAYSIZE(headers), L"chatgpt-account-id: ");
            wcscat_s(headers, ARRAYSIZE(headers), account);
            wcscat_s(headers, ARRAYSIZE(headers), L"\r\n");
        }
    }
    if (payload) wcscat_s(headers, ARRAYSIZE(headers), L"Content-Type: application/json\r\n");
    HINTERNET session = WinHttpOpen(L"quota-hud-native/1.0", WINHTTP_ACCESS_TYPE_AUTOMATIC_PROXY,
                                    WINHTTP_NO_PROXY_NAME, WINHTTP_NO_PROXY_BYPASS, 0);
    if (!session) return NULL;
    WinHttpSetTimeouts(session, 5000, 7000, 10000, 15000);
    HINTERNET connection = WinHttpConnect(session, host, INTERNET_DEFAULT_HTTPS_PORT, 0);
    HINTERNET req = connection ? WinHttpOpenRequest(connection, payload ? L"POST" : L"GET", path,
                                                     NULL, NULL, NULL, WINHTTP_FLAG_SECURE) : NULL;
    DWORD bytes = payload ? (DWORD)strlen(payload) : 0;
    DWORD size = sizeof(*status), redirect = WINHTTP_OPTION_REDIRECT_POLICY_NEVER;
    if (req && WinHttpSetOption(req, WINHTTP_OPTION_REDIRECT_POLICY, &redirect, sizeof(redirect)) &&
        WinHttpSendRequest(req, headers, (DWORD)-1, (LPVOID)payload, bytes, bytes, 0) &&
        WinHttpReceiveResponse(req, NULL) &&
        WinHttpQueryHeaders(req, WINHTTP_QUERY_STATUS_CODE | WINHTTP_QUERY_FLAG_NUMBER, NULL, status, &size, NULL) &&
        *status >= 200 && *status < 300) {
        size_t length = 0;
        for (;;) {
            char buffer[8192];
            DWORD got = 0;
            if (!WinHttpReadData(req, buffer, sizeof(buffer), &got) || length + got > 4 * 1024 * 1024) {
                free(text);
                text = NULL;
                break;
            }
            char *grown = realloc(text, length + got + 1);
            if (!grown) { free(text); text = NULL; break; }
            text = grown;
            memcpy(text + length, buffer, got);
            length += got;
            text[length] = 0;
            if (!got) break;
        }
    }
    SecureZeroMemory(headers, sizeof(headers));
    if (req) WinHttpCloseHandle(req);
    if (connection) WinHttpCloseHandle(connection);
    WinHttpCloseHandle(session);
    return text;
}

static void auth_claims(const wchar_t *access, wchar_t *account, time_t *expiry)
{
    const wchar_t *start = wcschr(access, L'.');
    const wchar_t *end = start ? wcschr(++start, L'.') : NULL;
    if (!end || end - start >= SECRET_SIZE || end == start) return;
    wchar_t encoded[SECRET_SIZE + 4];
    size_t length = end - start;
    for (size_t i = 0; i < length; ++i) {
        encoded[i] = start[i] == L'-' ? L'+' : start[i] == L'_' ? L'/' : start[i];
    }
    while (length % 4) encoded[length++] = L'=';
    encoded[length] = 0;
    char decoded[SECRET_SIZE];
    DWORD bytes = sizeof(decoded) - 1;
    if (!CryptStringToBinaryW(encoded, (DWORD)length, CRYPT_STRING_BASE64, (BYTE *)decoded, &bytes, NULL, NULL)) return;
    decoded[bytes] = 0;
    Json j;
    if (!parse(&j, decoded)) return;
    double n;
    if (number(&j, field(&j, 0, "exp"), &n) && n > 0 && n < 1e12) *expiry = (time_t)n;
    if (!*account) {
        string(&j, field(&j, field(&j, 0, "https://api.openai.com/auth"), "chatgpt_account_id"), account, ACCOUNT_SIZE);
    }
    free(j.tokens);
}

static BOOL refresh_access(const wchar_t *refresh, wchar_t *access)
{
    static wchar_t input_token[SECRET_SIZE], cached_refresh[SECRET_SIZE], cached_access[SECRET_SIZE];
    static time_t cached_at;
    if (!*refresh || wcspbrk(refresh, L"\"\\\r\n")) return FALSE;
    if (cached_at && !wcscmp(input_token, refresh) && time(NULL) - cached_at < 3000) {
        wcscpy_s(access, SECRET_SIZE, cached_access);
        return TRUE;
    }
    const wchar_t *token = cached_at && !wcscmp(input_token, refresh) ? cached_refresh : refresh;
    char utf8[SECRET_SIZE * 3], payload[sizeof(utf8) + 160];
    if (!WideCharToMultiByte(CP_UTF8, 0, token, -1, utf8, sizeof(utf8), NULL, NULL)) return FALSE;
    sprintf_s(payload, sizeof(payload), "{\"client_id\":\"app_EMoamEEZ73f0CkXaXp7hrann\","
              "\"grant_type\":\"refresh_token\",\"refresh_token\":\"%s\",\"scope\":\"openid profile email\"}", utf8);
    DWORD status;
    char *text = request(L"auth.openai.com", L"/oauth/token", NULL, NULL, payload, &status);
    SecureZeroMemory(utf8, sizeof(utf8));
    SecureZeroMemory(payload, sizeof(payload));
    Json j;
    BOOL ok = FALSE;
    if (parse(&j, text)) {
        wchar_t renewed[SECRET_SIZE], rotated[SECRET_SIZE];
        if (string(&j, field(&j, 0, "access_token"), renewed, ARRAYSIZE(renewed)) && *renewed) {
            if (string(&j, field(&j, 0, "refresh_token"), rotated, ARRAYSIZE(rotated)) && *rotated) {
                wcscpy_s(cached_refresh, ARRAYSIZE(cached_refresh), rotated);
            } else if (token != cached_refresh) {
                wcscpy_s(cached_refresh, ARRAYSIZE(cached_refresh), refresh);
            }
            wcscpy_s(input_token, ARRAYSIZE(input_token), refresh);
            wcscpy_s(cached_access, ARRAYSIZE(cached_access), renewed);
            wcscpy_s(access, SECRET_SIZE, renewed);
            cached_at = time(NULL);
            ok = TRUE;
        }
        free(j.tokens);
    }
    free(text);
    return ok;
}

static void note(wchar_t *out, DWORD status)
{
    if (status == 401 || status == 403) wcscpy_s(out, 96, L"凭据无效或登录已过期");
    else if (!status) wcscpy_s(out, 96, L"网络连接失败");
    else if (status >= 200 && status < 300) wcscpy_s(out, 96, L"接口未返回有效数据");
    else swprintf_s(out, 96, L"接口错误 %lu", status);
}

static void update_delta(Snapshot *s)
{
    SYSTEMTIME now;
    GetLocalTime(&now);
    int today = now.wYear * 10000 + now.wMonth * 100 + now.wDay;
    FILE *file;
    int date = 0;
    double previous = 0;
    if (!_wfopen_s(&file, history, L"r")) {
        if (fscanf_s(file, "%d %lf", &date, &previous) != 2) date = 0;
        fclose(file);
    }
    if (date != today && !_wfopen_s(&file, history, L"w")) {
        fprintf(file, "%d %.17g\n", today, s->balance);
        fclose(file);
    }
    s->has_delta = TRUE;
    s->delta = date == today ? s->balance - previous : 0;
}

void collect(const Config *cfg, Snapshot *s)
{
    memset(s, 0, sizeof(*s));
    s->timestamp = time(NULL);
    DWORD status;
    if (*cfg->deepseek) {
        char *text = request(L"api.deepseek.com", L"/user/balance", cfg->deepseek, NULL, NULL, &status);
        s->balance_ok = parse_balance(text, s);
        free(text);
        if (s->balance_ok) update_delta(s);
        else note(s->balance_note, status);
    } else wcscpy_s(s->balance_note, ARRAYSIZE(s->balance_note), L"未配置 API Key");

    wchar_t home[MAX_PATH], path[MAX_PATH], access[SECRET_SIZE], account[ACCOUNT_SIZE];
    BOOL home_ok = codex_home(home, ARRAYSIZE(home));
    wcscpy_s(access, ARRAYSIZE(access), cfg->access);
    wcscpy_s(account, ARRAYSIZE(account), cfg->account);
    if (!*access && home_ok && swprintf_s(path, ARRAYSIZE(path), L"%ls\\auth.json", home) >= 0) {
        char *text = read_file(path);
        Json j;
        if (parse(&j, text)) {
            wchar_t refresh[SECRET_SIZE];
            int tokens = field(&j, 0, "tokens");
            string(&j, field(&j, tokens, "access_token"), access, ARRAYSIZE(access));
            if (!*account) string(&j, field(&j, tokens, "account_id"), account, ARRAYSIZE(account));
            if (!*account) string(&j, field(&j, 0, "account_id"), account, ARRAYSIZE(account));
            string(&j, field(&j, tokens, "refresh_token"), refresh, ARRAYSIZE(refresh));
            time_t expiry = 0;
            auth_claims(access, account, &expiry);
            if (expiry && expiry < time(NULL) + 120) refresh_access(refresh, access);
            SecureZeroMemory(refresh, sizeof(refresh));
            free(j.tokens);
        }
        free(text);
    }
    if (*access) {
        s->source = CODEX;
        char *text = request(L"chatgpt.com", L"/backend-api/wham/usage", access, account, NULL, &status);
        s->allowance_ok = parse_allowance(text, s);
        if (!s->allowance_ok) note(s->allowance_note, status);
        free(text);
    } else if (*cfg->admin) {
        s->source = ADMIN;
        s->budget = cfg->budget;
        time_t current = time(NULL);
        struct tm month;
        localtime_s(&month, &current);
        month.tm_mday = 1;
        month.tm_hour = month.tm_min = month.tm_sec = 0;
        month.tm_isdst = -1;
        swprintf_s(path, ARRAYSIZE(path), L"/v1/organization/costs?start_time=%lld&bucket_width=1d&limit=31",
                   (long long)mktime(&month));
        char *text = request(L"api.openai.com", path, cfg->admin, NULL, NULL, &status);
        s->allowance_ok = parse_costs(text, &s->spent);
        if (!s->allowance_ok) note(s->allowance_note, status);
        free(text);
    } else wcscpy_s(s->allowance_note, ARRAYSIZE(s->allowance_note), L"未连接 ChatGPT");
    if (home_ok && s->source != CODEX) s->tokens = local_tokens(home);
    SecureZeroMemory(access, sizeof(access));
}
