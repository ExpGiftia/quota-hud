#ifndef QUOTA_H
#define QUOTA_H

#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <time.h>

enum { SECRET_SIZE = 8192, ACCOUNT_SIZE = 256 };

typedef struct {
    wchar_t deepseek[SECRET_SIZE], access[SECRET_SIZE], admin[SECRET_SIZE];
    wchar_t account[ACCOUNT_SIZE], hotkey[32];
    double budget;
    int interval, x, y;
    BOOL placed, topmost, fullscreen, adaptive, collapsed, autostart;
} Config;

typedef struct {
    BOOL available;
    double used;
    time_t reset;
} Limit;

typedef enum { LOCAL, CODEX, ADMIN } Source;

typedef struct {
    BOOL balance_ok, allowance_ok, has_delta;
    Source source;
    time_t timestamp;
    double balance, delta, spent, budget;
    long long tokens;
    Limit short_limit, weekly;
    wchar_t currency[8], plan[40], credits[40];
    wchar_t balance_note[96], allowance_note[96];
} Snapshot;

typedef struct {
    double balance;
    double last_balance;
    wchar_t currency[8];
} BalanceBaseline;

BOOL data_init(void);
void config_load(Config *cfg);
BOOL config_save(const Config *cfg);
BOOL snapshot_load(Snapshot *snapshot);
void snapshot_save(const Snapshot *snapshot);
void collect(const Config *cfg, Snapshot *snapshot);
BOOL parse_balance(const char *json, Snapshot *snapshot);
BOOL parse_allowance(const char *json, Snapshot *snapshot);
BOOL parse_costs(const char *json, double *total);
double remaining_fraction(double balance, double reference);
void update_balance_baseline(BalanceBaseline *baseline, const Snapshot *latest);
double session_balance_fraction(const BalanceBaseline *baseline, const Snapshot *latest);

#endif
