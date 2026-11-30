#include "quota.h"
#include <math.h>
#include <stdio.h>
#include <wchar.h>

#define CHECK(condition) do { if (!(condition)) { \
    fprintf(stderr, "Failed at line %d: %s\n", __LINE__, #condition); return 1; \
} } while (0)

int main(void)
{
    Snapshot snapshot = { 0 };
    CHECK(parse_balance("{\"balance_infos\":[{\"currency\":\"USD\",\"total_balance\":3},"
                        "{\"currency\":\"CNY\",\"total_balance\":\"128.40\"}]}", &snapshot));
    CHECK(fabs(snapshot.balance - 128.40) < 0.0001);
    CHECK(!wcscmp(snapshot.currency, L"CNY"));
    CHECK(!parse_balance("{\"balance_infos\":[]}", &snapshot));
    CHECK(!parse_balance(NULL, &snapshot));
    CHECK(!parse_balance("{\"balance_infos\":", &snapshot));
    CHECK(remaining_fraction(25, 100) == 0.25);
    CHECK(remaining_fraction(101, 100) == 1);
    CHECK(remaining_fraction(-10, 100) == 0);
    CHECK(remaining_fraction(25, 0) < 0);
    BalanceBaseline baseline = { 0 };
    snapshot.balance_ok = TRUE;
    snapshot.balance = 100;
    CHECK(session_balance_fraction(&baseline, &snapshot) < 0);
    update_balance_baseline(&baseline, &snapshot);
    CHECK(session_balance_fraction(&baseline, &snapshot) == 1);
    snapshot.balance = 73;
    update_balance_baseline(&baseline, &snapshot);
    CHECK(session_balance_fraction(&baseline, &snapshot) == 0.73);
    snapshot.balance = 120;
    update_balance_baseline(&baseline, &snapshot);
    CHECK(baseline.balance == 120);
    CHECK(session_balance_fraction(&baseline, &snapshot) == 1);
    snapshot.balance = 90;
    update_balance_baseline(&baseline, &snapshot);
    CHECK(session_balance_fraction(&baseline, &snapshot) == 0.75);
    snapshot.balance_ok = FALSE;
    snapshot.balance = 0;
    update_balance_baseline(&baseline, &snapshot);
    snapshot.balance_ok = TRUE;
    snapshot.balance = 90;
    update_balance_baseline(&baseline, &snapshot);
    CHECK(session_balance_fraction(&baseline, &snapshot) == 0.75);
    snapshot.balance = 100;
    update_balance_baseline(&baseline, &snapshot);
    CHECK(session_balance_fraction(&baseline, &snapshot) == 1);
    snapshot.balance = 50;
    update_balance_baseline(&baseline, &snapshot);
    CHECK(session_balance_fraction(&baseline, &snapshot) == 0.5);
    BalanceBaseline restarted = { 0 };
    snapshot.balance_ok = FALSE;
    update_balance_baseline(&restarted, &snapshot);
    snapshot.balance_ok = TRUE;
    snapshot.balance = 0;
    update_balance_baseline(&restarted, &snapshot);
    CHECK(session_balance_fraction(&restarted, &snapshot) < 0);
    snapshot.balance = 73;
    update_balance_baseline(&restarted, &snapshot);
    CHECK(session_balance_fraction(&restarted, &snapshot) == 1);

    CHECK(parse_allowance("{\"plan_type\":\"pro\",\"rate_limit\":{"
                          "\"primary_window\":{\"used_percent\":32.25,\"reset_at\":1770000000},"
                          "\"secondaryWindow\":{\"usedPercentage\":101,\"resets_in_seconds\":3600}},"
                          "\"credits\":{\"balance\":\"553\"}}", &snapshot));
    CHECK(snapshot.short_limit.available && snapshot.short_limit.used == 32.25);
    CHECK(snapshot.short_limit.reset == 1770000000);
    CHECK(snapshot.weekly.available && snapshot.weekly.used == 100 && snapshot.weekly.reset > time(NULL));
    CHECK(!wcscmp(snapshot.credits, L"553") && !wcscmp(snapshot.plan, L"pro"));
    Snapshot invalid = { 0 };
    CHECK(!parse_allowance("{\"primary\":{\"used_pct\":null}}", &invalid));
    CHECK(!parse_allowance("{\"primary\":{\"used_pct\":-}}", &invalid));

    double total = 0;
    CHECK(parse_costs("{\"data\":[{\"results\":[{\"amount\":{\"value\":2.75}},"
                      "{\"amount\":{\"value\":\"0.25\"}}]},{\"results\":[]}]}", &total));
    CHECK(total == 3.0);
    CHECK(!parse_costs("{\"error\":{\"message\":\"invalid key\"}}", &total));
    puts("DeepSeek, Codex quota and OpenAI Costs fixtures passed.");
    return 0;
}
