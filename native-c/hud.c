#define COBJMACROS
#include "quota.h"
#include "text_renderer.h"
#include <commctrl.h>
#include <shellapi.h>
#include <wincodec.h>
#include <windowsx.h>
#include <dwmapi.h>
#include <process.h>
#include <float.h>
#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <wchar.h>

enum {
    HUD_WIDTH = 184, HUD_HEIGHT = 168, STRIP_WIDTH = 34, COMPACT_PERCENT = 88,
    HUD_RADIUS = 32, STRIP_RADIUS = STRIP_WIDTH / 2,
    GLASS_ALPHA = 198, GLASS_RIM_ALPHA = 32,
    T_REFRESH = 1, T_FULLSCREEN, T_CLOCK, T_SAVE,
    WM_TRAY = WM_APP + 1, WM_READY, WM_MENU_SELECT,
    CMD_SHOW = 100, CMD_REFRESH, CMD_TOP, CMD_ADAPT, CMD_RECOLOR, CMD_SETTINGS, CMD_COLLAPSE, CMD_EXIT,
    ID_DS = 200, ID_ACCESS, ID_ACCOUNT, ID_ADMIN, ID_BUDGET, ID_INTERVAL, ID_HOTKEY,
    ID_TOP, ID_FULL, ID_ADAPT, ID_START
};

typedef struct { COLORREF tint, deep, edge, light, text, muted, track, green, amber, red; } Palette;
typedef struct { Config config; Snapshot snapshot; HWND target; } Job;

static HINSTANCE instance;
static HWND hud, settings, tooltip, popup;
static HFONT font_settings;
static UINT hud_dpi = USER_DEFAULT_SCREEN_DPI;
static NOTIFYICONDATAW icon;
static Config config;
static Snapshot snapshot;
static BalanceBaseline deepseek_baseline;
static Palette palette;
static Job *running;
static BOOL refresh_pending, user_visible = TRUE, moving, sizing, theme_changed, config_dirty;
static time_t last_painted_minute;
static POINT mouse_start, window_start;
static UINT taskbar_created;
static wchar_t tooltip_text[560];

static int compact(int value)
{
    return MulDiv(value, COMPACT_PERCENT, 100);
}

static int compact_dpi(int value, UINT dpi)
{
    return MulDiv(value, COMPACT_PERCENT * (int)dpi, 100 * USER_DEFAULT_SCREEN_DPI);
}

typedef struct { COLORREF panel, field, text, muted, border, selected, accent, on_accent; } Chrome;
static Chrome chrome;
static BOOL chrome_dark;
static HBRUSH panel_brush, field_brush;

static BOOL light_app_theme(void)
{
    DWORD light = 1, size = sizeof(light);
    RegGetValueW(HKEY_CURRENT_USER, L"Software\\Microsoft\\Windows\\CurrentVersion\\Themes\\Personalize",
                 L"AppsUseLightTheme", RRF_RT_REG_DWORD, NULL, &light, &size);
    return light != 0;
}

static void style_frame(HWND window)
{
    if (!window) return;
    DWORD dark = chrome_dark, corner = 2;
    DwmSetWindowAttribute(window, 20, &dark, sizeof(dark)); /* Immersive dark mode */
    DwmSetWindowAttribute(window, 33, &corner, sizeof(corner)); /* Rounded window corners */
    DwmSetWindowAttribute(window, 35, &chrome.panel, sizeof(chrome.panel)); /* Caption background */
    DwmSetWindowAttribute(window, 36, &chrome.text, sizeof(chrome.text)); /* Caption text */
}

static void apply_chrome_theme(BOOL dark)
{
    if (panel_brush && dark == chrome_dark) return;
    chrome_dark = dark;
    chrome = dark
        ? (Chrome){ RGB(25, 29, 38), RGB(37, 43, 56), RGB(243, 246, 252), RGB(176, 189, 211),
                    RGB(74, 84, 105), RGB(48, 60, 83), RGB(169, 195, 255), RGB(18, 32, 62) }
        : (Chrome){ RGB(247, 249, 253), RGB(233, 239, 247), RGB(26, 37, 56), RGB(70, 85, 108),
                    RGB(179, 195, 217), RGB(222, 234, 251), RGB(31, 86, 177), RGB(255, 255, 255) };
    if (panel_brush) DeleteObject(panel_brush);
    if (field_brush) DeleteObject(field_brush);
    panel_brush = CreateSolidBrush(chrome.panel);
    field_brush = CreateSolidBrush(chrome.field);
    if (settings) {
        style_frame(settings);
        RedrawWindow(settings, NULL, NULL, RDW_INVALIDATE | RDW_ERASE | RDW_ALLCHILDREN);
    }
    if (popup) InvalidateRect(popup, NULL, FALSE);
}

static void apply_system_theme(void)
{
    apply_chrome_theme(!light_app_theme());
}

static void rounded_box(HDC dc, RECT rect, int radius, COLORREF fill, COLORREF edge)
{
    HBRUSH brush = CreateSolidBrush(fill);
    HPEN pen = CreatePen(PS_SOLID, 1, edge);
    HGDIOBJ old_brush = SelectObject(dc, brush), old_pen = SelectObject(dc, pen);
    RoundRect(dc, rect.left, rect.top, rect.right, rect.bottom, radius, radius);
    SelectObject(dc, old_pen);
    SelectObject(dc, old_brush);
    DeleteObject(pen);
    DeleteObject(brush);
}

static void chrome_label(HDC dc, HFONT font, RECT rect, const wchar_t *text, COLORREF color, UINT align)
{
    HGDIOBJ previous = SelectObject(dc, font);
    SetBkMode(dc, TRANSPARENT);
    SetTextColor(dc, color);
    DrawTextW(dc, text, -1, &rect, DT_SINGLELINE | DT_VCENTER | DT_NOPREFIX | DT_END_ELLIPSIS | align);
    SelectObject(dc, previous);
}

static COLORREF mix(COLORREF a, COLORREF b, unsigned percent)
{
    return RGB((GetRValue(a) * (100 - percent) + GetRValue(b) * percent) / 100,
               (GetGValue(a) * (100 - percent) + GetGValue(b) * percent) / 100,
               (GetBValue(a) * (100 - percent) + GetBValue(b) * percent) / 100);
}

static COLORREF desktop_seed(void)
{
    COLORREF seed = GetSysColor(COLOR_BACKGROUND);
    wchar_t path[MAX_PATH];
    if (!SystemParametersInfoW(SPI_GETDESKWALLPAPER, ARRAYSIZE(path), path, 0) || !*path) return seed;
    IWICImagingFactory *factory = NULL;
    IWICBitmapDecoder *decoder = NULL;
    IWICBitmapFrameDecode *frame = NULL;
    IWICBitmapScaler *scaler = NULL;
    IWICFormatConverter *converter = NULL;
    BYTE pixels[12 * 12 * 3];
    if (SUCCEEDED(CoCreateInstance(&CLSID_WICImagingFactory, NULL, CLSCTX_INPROC_SERVER,
                                  &IID_IWICImagingFactory, (void **)&factory)) &&
        SUCCEEDED(IWICImagingFactory_CreateDecoderFromFilename(factory, path, NULL, GENERIC_READ,
                                                             WICDecodeMetadataCacheOnDemand, &decoder)) &&
        SUCCEEDED(IWICBitmapDecoder_GetFrame(decoder, 0, &frame)) &&
        SUCCEEDED(IWICImagingFactory_CreateBitmapScaler(factory, &scaler)) &&
        SUCCEEDED(IWICBitmapScaler_Initialize(scaler, (IWICBitmapSource *)frame, 12, 12,
                                             WICBitmapInterpolationModeFant)) &&
        SUCCEEDED(IWICImagingFactory_CreateFormatConverter(factory, &converter)) &&
        SUCCEEDED(IWICFormatConverter_Initialize(converter, (IWICBitmapSource *)scaler, &GUID_WICPixelFormat24bppBGR,
                                                WICBitmapDitherTypeNone, NULL, 0, WICBitmapPaletteTypeCustom)) &&
        SUCCEEDED(IWICFormatConverter_CopyPixels(converter, NULL, 36, sizeof(pixels), pixels))) {
        unsigned r = 0, g = 0, b = 0;
        for (size_t i = 0; i < sizeof(pixels); i += 3) {
            b += pixels[i];
            g += pixels[i + 1];
            r += pixels[i + 2];
        }
        seed = RGB(r / 144, g / 144, b / 144);
    }
    if (converter) IWICFormatConverter_Release(converter);
    if (scaler) IWICBitmapScaler_Release(scaler);
    if (frame) IWICBitmapFrameDecode_Release(frame);
    if (decoder) IWICBitmapDecoder_Release(decoder);
    if (factory) IWICImagingFactory_Release(factory);
    return seed;
}

static void recolor(void)
{
    COLORREF seed = config.adaptive ? desktop_seed() : RGB(98, 112, 143);
    BOOL light = config.adaptive ?
        (GetRValue(seed) * 21 + GetGValue(seed) * 72 + GetBValue(seed) * 7 > 13500) : light_app_theme();
    if (light) {
        palette = (Palette){ mix(RGB(251, 251, 251), seed, 5), mix(RGB(235, 235, 235), seed, 7),
            RGB(167, 168, 171), RGB(255, 255, 255), RGB(22, 27, 34), RGB(34, 42, 51),
            RGB(170, 177, 186), RGB(10, 83, 61), RGB(93, 58, 7), RGB(129, 32, 43) };
    } else {
        palette = (Palette){ mix(RGB(38, 39, 42), seed, 6), mix(RGB(23, 24, 28), seed, 5),
            RGB(75, 77, 85), RGB(143, 146, 156), RGB(248, 249, 252), RGB(195, 199, 209),
            RGB(84, 88, 99), RGB(162, 233, 210), RGB(255, 213, 147), RGB(255, 173, 181) };
    }
    theme_changed = FALSE;
    if (hud) InvalidateRect(hud, NULL, FALSE);
}

static int CALLBACK check_font(const LOGFONTW *face, const TEXTMETRICW *metrics, DWORD type, LPARAM found)
{
    (void)face;
    (void)metrics;
    (void)type;
    *(BOOL *)found = TRUE;
    return 0;
}

static HFONT make_font(int height, int weight, int angle)
{
    static wchar_t family[LF_FACESIZE];
    if (!*family) {
        const wchar_t *names[] = { L"Source Han Sans CN", L"Source Han Sans SC", L"Microsoft YaHei UI" };
        HDC dc = GetDC(NULL);
        LOGFONTW query = { .lfCharSet = DEFAULT_CHARSET };
        for (size_t i = 0; dc && i < ARRAYSIZE(names); ++i) {
            BOOL found = FALSE;
            wcscpy_s(query.lfFaceName, ARRAYSIZE(query.lfFaceName), names[i]);
            EnumFontFamiliesExW(dc, &query, check_font, (LPARAM)&found, 0);
            if (found) {
                wcscpy_s(family, ARRAYSIZE(family), names[i]);
                break;
            }
        }
        if (dc) ReleaseDC(NULL, dc);
        if (!*family) wcscpy_s(family, ARRAYSIZE(family), L"Segoe UI");
    }
    return CreateFontW(-height, 0, angle, angle, weight, FALSE, FALSE, FALSE, DEFAULT_CHARSET, OUT_DEFAULT_PRECIS,
                       CLIP_DEFAULT_PRECIS, ANTIALIASED_QUALITY, DEFAULT_PITCH, family);
}

static void meter(int y, const wchar_t *caption, Limit limit)
{
    wchar_t value[24] = L"—";
    COLORREF color = palette.muted;
    text_renderer_label(HUD_DETAIL, palette.muted, 18, y - 5, 43, y + 14, caption, DT_LEFT);
    text_renderer_fill(mix(palette.deep, palette.track, 66), 45, y + 3, 82, 5, 2.5f);
    if (limit.available) {
        swprintf_s(value, ARRAYSIZE(value), L"%.0f%%", limit.used);
        color = limit.used >= 85 ? palette.red : limit.used >= 60 ? palette.amber : palette.green;
        int width = (int)(82 * min(100.0, max(0.0, limit.used)) / 100.0 + 0.5);
        if (width) text_renderer_fill(color, 45, y + 3, width, 5, min(2.5f, (float)width / 2.0f));
    }
    text_renderer_label(HUD_DETAIL, color, 132, y - 5, 166, y + 14, value, DT_RIGHT);
}

static void countdown(time_t reset, wchar_t *text, size_t size)
{
    text[0] = 0;
    if (!reset) return;
    time_t minutes = max(0, reset - time(NULL)) / 60;
    if (minutes >= 1440) swprintf_s(text, size, L"%lld天 %lld小时", minutes / 1440, minutes / 60 % 24);
    else if (minutes >= 60) swprintf_s(text, size, L"%lld小时 %lld分", minutes / 60, minutes % 60);
    else swprintf_s(text, size, L"%lld分", minutes);
}

static const wchar_t *currency_symbol(void)
{
    return wcscmp(snapshot.currency, L"CNY") ? L"$" : L"¥";
}

static double deepseek_fraction(void)
{
    return session_balance_fraction(&deepseek_baseline, &snapshot);
}

static void paint_content(int width)
{
    const int height = HUD_HEIGHT;

    wchar_t value[128], detail[128], reset[40];
    if (snapshot.balance_ok) swprintf_s(value, ARRAYSIZE(value), L"%ls%.2f", currency_symbol(), snapshot.balance);
    else wcscpy_s(value, ARRAYSIZE(value), L"—");
    if (config.collapsed) {
        text_renderer_label(HUD_HEADING, palette.text, 0, 5, width, 28, L"‹", DT_CENTER);
        if (snapshot.source == CODEX && snapshot.short_limit.available && snapshot.weekly.available) {
            swprintf_s(detail, ARRAYSIZE(detail), L"%ls  ·  %.0f%% / %.0f%%", value,
                       snapshot.short_limit.used, snapshot.weekly.used);
        } else if (snapshot.source == ADMIN && snapshot.allowance_ok) {
            swprintf_s(detail, ARRAYSIZE(detail), L"%ls  ·  $%.2f", value, snapshot.spent);
        } else if (snapshot.source == CODEX && (snapshot.short_limit.available || snapshot.weekly.available)) {
            Limit limit = snapshot.short_limit.available ? snapshot.short_limit : snapshot.weekly;
            swprintf_s(detail, ARRAYSIZE(detail), L"%ls  ·  %.0f%%", value, limit.used);
        } else if (snapshot.tokens) swprintf_s(detail, ARRAYSIZE(detail), L"%ls  ·  %.1fk", value, snapshot.tokens / 1000.0);
        else wcscpy_s(detail, ARRAYSIZE(detail), value);
        text_renderer_vertical(palette.text, width, height, detail);
        return;
    }

    text_renderer_fill(snapshot.balance_ok ? palette.green : palette.track, 18, 18, 6, 6, 3.0f);
    text_renderer_label(HUD_HEADING, palette.text, 30, 12, 119, 30, L"DEEPSEEK", DT_LEFT);
    double fraction = deepseek_fraction();
    COLORREF remaining = fraction < 0 ? palette.muted : fraction <= 0.15 ? palette.red :
                          fraction <= 0.35 ? palette.amber : palette.green;
    wchar_t percentage[12] = L"—";
    if (fraction >= 0) swprintf_s(percentage, ARRAYSIZE(percentage), L"%.0f%%", fraction * 100);
    text_renderer_ring(148.0f, 46.0f, mix(palette.deep, palette.track, 74), remaining, (float)fraction);
    text_renderer_label(HUD_RING, remaining, 128, 30, 168, 62, percentage, DT_CENTER);
    text_renderer_label(wcslen(value) > 7 ? HUD_BALANCE_SMALL : HUD_BALANCE,
                        snapshot.balance_ok ? palette.text : palette.muted, 18, 29, 125, 61, value, DT_LEFT);
    COLORREF status = palette.muted;
    if (snapshot.balance_ok && snapshot.has_delta) {
        swprintf_s(detail, ARRAYSIZE(detail), L"今日 %+.2f", snapshot.delta);
        if (snapshot.delta > 0.005) status = palette.green;
        else if (snapshot.delta < -0.005) status = palette.amber;
    } else wcscpy_s(detail, ARRAYSIZE(detail), *snapshot.balance_note ? snapshot.balance_note : L"等待刷新");
    text_renderer_label(HUD_META, status, 18, 59, 166, 77, detail, DT_LEFT);
    text_renderer_fill(mix(palette.deep, palette.track, 57), 18, 81, 148, 1, 0.5f);
    text_renderer_label(HUD_HEADING, palette.text, 18, 87, 166, 106,
          snapshot.source == ADMIN ? L"OPENAI" : L"CHATGPT", DT_LEFT);
    if (snapshot.source == CODEX && snapshot.allowance_ok) {
        countdown(snapshot.short_limit.reset, reset, ARRAYSIZE(reset));
        swprintf_s(detail, ARRAYSIZE(detail), L"%ls%ls%ls", snapshot.plan,
                   *snapshot.plan && *reset ? L" · " : L"", reset);
        meter(123, L"5h", snapshot.short_limit);
        meter(145, L"周", snapshot.weekly);
    } else if (snapshot.source == ADMIN && snapshot.allowance_ok) {
        swprintf_s(detail, ARRAYSIZE(detail), L"已用 $%.2f", snapshot.spent);
        Limit budget = { snapshot.budget > 0, snapshot.budget > 0 ? 100 * snapshot.spent / snapshot.budget : 0, 0 };
        meter(123, L"本月", budget);
    } else {
        if (snapshot.tokens) swprintf_s(detail, ARRAYSIZE(detail), L"本地今日 %.1fk tokens", snapshot.tokens / 1000.0);
        else wcscpy_s(detail, ARRAYSIZE(detail), *snapshot.allowance_note ? snapshot.allowance_note : L"等待刷新");
        if (snapshot.source != ADMIN) {
            meter(123, L"5h", snapshot.short_limit);
            meter(145, L"周", snapshot.weekly);
        }
    }
    text_renderer_label(HUD_META, palette.muted, 18, 104, 166, 122, detail, DT_LEFT);
}

/* Coverage for rounded corners, including the straight edge against the dock. */
static unsigned coverage(double x, double y, int width, int height, double radius,
                         double inset, BOOL docked)
{
    double left = x - (inset + radius);
    double right = (width - inset - radius) - x;
    double top = y - (inset + radius);
    double bottom = (height - inset - radius) - y;
    double dx = docked ? left : min(left, right);
    double dy = min(top, bottom);
    double distance = dx < 0.0 && dy < 0.0 ? hypot(dx, dy) : max(0.0, -min(dx, dy));
    double inside = radius + 0.5 - distance;
    return (unsigned)(255 * max(0.0, min(1.0, inside)));
}

static DWORD over_glass(DWORD dark, DWORD light, COLORREF glass, unsigned glass_alpha)
{
    /* Direct2D draws grayscale-antialiased text into RGB. Two mattes recover its coverage
       and premultiplied color without assigning the glass opacity to text. */
    dark &= 0xFFFFFF;
    light &= 0xFFFFFF;
    if (dark == light) return dark | 0xFF000000;
    if (dark == 0 && light == 0xFFFFFF) {
        return (glass_alpha << 24) |
               (((GetRValue(glass) * glass_alpha + 127) / 255) << 16) |
               (((GetGValue(glass) * glass_alpha + 127) / 255) << 8) |
               ((GetBValue(glass) * glass_alpha + 127) / 255);
    }
    unsigned pass = 0, result = 0;
    for (unsigned shift = 0; shift < 24; shift += 8) {
        unsigned low = (dark >> shift) & 255, high = (light >> shift) & 255;
        pass = max(pass, high > low ? high - low : 0);
    }
    unsigned behind = (glass_alpha * pass + 127) / 255;
    unsigned alpha = 255 - pass + behind;
    for (unsigned shift = 0; shift < 24; shift += 8) {
        unsigned low = (dark >> shift) & 255, base = (glass >> (16 - shift)) & 255;
        unsigned channel = low + (base * behind + 127) / 255;
        result |= min(channel, alpha) << shift;
    }
    return result | (alpha << 24);
}

static BOOL render_layer(HWND window, BOOL check_text)
{
    RECT bounds;
    GetWindowRect(window, &bounds);
    int width = bounds.right - bounds.left, height = bounds.bottom - bounds.top;
    int logical_width = config.collapsed ? STRIP_WIDTH : HUD_WIDTH;
    if (width <= 0 || height <= 0) return FALSE;
    HDC screen = GetDC(NULL);
    if (!screen) return FALSE;
    HDC dc[2] = { CreateCompatibleDC(screen), CreateCompatibleDC(screen) };
    HBITMAP bitmap[2] = { NULL, NULL };
    HGDIOBJ old[2] = { NULL, NULL };
    DWORD *pixels[2] = { NULL, NULL };
    BITMAPINFO info = { .bmiHeader = { .biSize = sizeof(BITMAPINFOHEADER),
        .biWidth = width, .biHeight = -height, .biPlanes = 1, .biBitCount = 32, .biCompression = BI_RGB } };
    BOOL ok = FALSE;
    for (int i = 0; i < ARRAYSIZE(dc); ++i) {
        if (!dc[i]) goto cleanup;
        bitmap[i] = CreateDIBSection(screen, &info, DIB_RGB_COLORS, (void **)&pixels[i], NULL, 0);
        if (!bitmap[i]) goto cleanup;
        old[i] = SelectObject(dc[i], bitmap[i]);
    }
    for (;;) {
        int pass;
        for (pass = 0; pass < 2; ++pass) {
            if (!text_renderer_begin(dc[pass], width, height, logical_width, HUD_HEIGHT, pass != 0)) break;
            paint_content(logical_width);
            if (!text_renderer_end(pixels[pass])) break;
        }
        if (pass == 2) break;
        if (!text_renderer_use_software()) goto cleanup;
    }
    GdiFlush();
    double scale = height / (double)HUD_HEIGHT;
    double radius = (config.collapsed ? STRIP_RADIUS : HUD_RADIUS) * scale;
    unsigned glyph_pixels = 0, glass_pixels = 0, antialiased_pixels = 0;
    COLORREF shades[101];
    for (unsigned i = 0; i < ARRAYSIZE(shades); ++i) shades[i] = mix(palette.tint, palette.deep, i);
    for (int y = 0; y < height; ++y) {
        unsigned vertical = (unsigned)(78 * y / height);
        for (int x = 0; x < width; ++x) {
            COLORREF tint = shades[vertical + (unsigned)(22 * x / width)];
            unsigned outer = coverage(x + 0.5, y + 0.5, width, height, radius, 0, config.collapsed);
            unsigned inner = coverage(x + 0.5, y + 0.5, width, height, radius - scale, scale, config.collapsed);
            unsigned rim = outer > inner ? outer - inner : 0;
            unsigned sheen = (unsigned)(47.0 * (width - x) / width * (height - y) / height);
            COLORREF color = mix(tint, mix(palette.edge, palette.light, sheen), rim * 100 / 255);
            unsigned opacity = (GLASS_ALPHA * outer + GLASS_RIM_ALPHA * rim + 127) / 255;
            size_t index = (size_t)y * width + x;
            pixels[0][index] = over_glass(pixels[0][index], pixels[1][index], color, opacity);
            if (check_text && x >= 30 * scale && x < 110 * scale && y >= 12 * scale && y < 30 * scale) {
                unsigned alpha = pixels[0][index] >> 24;
                if (alpha >= 250) ++glyph_pixels;
                if (alpha == GLASS_ALPHA) ++glass_pixels;
                if (alpha > GLASS_ALPHA + 3 && alpha < 250) ++antialiased_pixels;
            }
        }
    }
    if (check_text && (glyph_pixels < 20 || glass_pixels < 20 || antialiased_pixels < 10)) goto cleanup;
    POINT origin = { 0, 0 }, destination = { bounds.left, bounds.top };
    SIZE size = { width, height };
    BLENDFUNCTION blend = { AC_SRC_OVER, 0, 255, AC_SRC_ALPHA };
    ok = UpdateLayeredWindow(window, screen, &destination, &size, dc[0], &origin, 0, &blend, ULW_ALPHA);

cleanup:
    for (int i = 0; i < ARRAYSIZE(dc); ++i) {
        if (old[i]) SelectObject(dc[i], old[i]);
        if (bitmap[i]) DeleteObject(bitmap[i]);
        if (dc[i]) DeleteDC(dc[i]);
    }
    ReleaseDC(NULL, screen);
    return ok;
}

static void update_tooltip(void)
{
    wchar_t ds[112], codex[300], primary[50] = L"—", weekly[50] = L"—", reset[40];
    if (snapshot.balance_ok) {
        double fraction = deepseek_fraction();
        if (fraction >= 0) swprintf_s(ds, ARRAYSIZE(ds), L"DeepSeek %ls%.2f · 剩余 %.0f%%",
                                     currency_symbol(), snapshot.balance, fraction * 100);
        else swprintf_s(ds, ARRAYSIZE(ds), L"DeepSeek %ls%.2f · 等待本次启动的有效余额", currency_symbol(), snapshot.balance);
    }
    else swprintf_s(ds, ARRAYSIZE(ds), L"DeepSeek · %ls", *snapshot.balance_note ? snapshot.balance_note : L"等待刷新");
    if (snapshot.source == CODEX && snapshot.allowance_ok) {
        if (snapshot.short_limit.available) {
            countdown(snapshot.short_limit.reset, reset, ARRAYSIZE(reset));
            swprintf_s(primary, ARRAYSIZE(primary), L"%.0f%%  %ls", snapshot.short_limit.used, reset);
        }
        if (snapshot.weekly.available) {
            countdown(snapshot.weekly.reset, reset, ARRAYSIZE(reset));
            swprintf_s(weekly, ARRAYSIZE(weekly), L"%.0f%%  %ls", snapshot.weekly.used, reset);
        }
        swprintf_s(codex, ARRAYSIZE(codex), L"ChatGPT %ls\n5 小时 %ls\n本周 %ls%ls%ls",
                   snapshot.plan, primary, weekly, *snapshot.credits ? L"\n剩余积分 " : L"", snapshot.credits);
    } else if (snapshot.source == ADMIN && snapshot.allowance_ok) {
        swprintf_s(codex, ARRAYSIZE(codex), L"OpenAI 本月 $%.2f / $%.2f", snapshot.spent, snapshot.budget);
    } else if (snapshot.tokens) {
        swprintf_s(codex, ARRAYSIZE(codex), L"%ls\n本地今日 %lld tokens", snapshot.allowance_note, snapshot.tokens);
    } else wcscpy_s(codex, ARRAYSIZE(codex), snapshot.allowance_note);
    swprintf_s(tooltip_text, ARRAYSIZE(tooltip_text), L"%ls\n%ls", ds, codex);
    TTTOOLINFOW tool = { .cbSize = sizeof(tool), .hwnd = hud, .uId = (UINT_PTR)hud, .lpszText = tooltip_text };
    SendMessageW(tooltip, TTM_UPDATETIPTEXTW, 0, (LPARAM)&tool);
}

static BOOL fullscreen_on_monitor(void)
{
    HWND active = GetForegroundWindow();
    if (!config.fullscreen || !active || active == hud || active == settings || active == GetShellWindow() ||
        IsIconic(active)) return FALSE;
    wchar_t class_name[48] = L"";
    GetClassNameW(active, class_name, ARRAYSIZE(class_name));
    if (!wcscmp(class_name, L"Progman") || !wcscmp(class_name, L"WorkerW")) return FALSE;
    HMONITOR monitor = MonitorFromWindow(hud, MONITOR_DEFAULTTONEAREST);
    if (MonitorFromWindow(active, MONITOR_DEFAULTTONEAREST) != monitor) return FALSE;
    MONITORINFO info = { .cbSize = sizeof(info) };
    RECT bounds;
    if (!GetMonitorInfoW(monitor, &info) || !GetWindowRect(active, &bounds)) return FALSE;
    RECT screen = info.rcMonitor;
    return bounds.left <= screen.left && bounds.top <= screen.top &&
           bounds.right >= screen.right && bounds.bottom >= screen.bottom;
}

static void sync_visibility(void)
{
    BOOL show = user_visible && !fullscreen_on_monitor();
    if (show != IsWindowVisible(hud)) ShowWindow(hud, show ? SW_SHOWNOACTIVATE : SW_HIDE);
}

static void position_hud(void)
{
    POINT anchor = { config.x, config.y };
    HMONITOR monitor = config.placed ? MonitorFromPoint(anchor, MONITOR_DEFAULTTONEAREST) :
                                      MonitorFromPoint((POINT){ 0, 0 }, MONITOR_DEFAULTTOPRIMARY);
    MONITORINFO info = { .cbSize = sizeof(info) };
    if (!GetMonitorInfoW(monitor, &info)) return;
    RECT work = info.rcWork;
    int width = compact_dpi(config.collapsed ? STRIP_WIDTH : HUD_WIDTH, hud_dpi);
    int height = compact_dpi(HUD_HEIGHT, hud_dpi);
    int x = config.placed ? config.x : work.right - width - 18;
    int y = config.placed ? config.y : work.bottom - height - 42;
    x = config.collapsed ? work.right - width : max(work.left, min(x, work.right - width));
    y = max(work.top, min(y, work.bottom - height));
    SetWindowPos(hud, config.topmost ? HWND_TOPMOST : HWND_NOTOPMOST, x, y, width, height, SWP_NOACTIVATE);
    InvalidateRect(hud, NULL, FALSE);
}

static unsigned __stdcall collect_job(void *arg)
{
    Job *job = arg;
    collect(&job->config, &job->snapshot);
    SecureZeroMemory(&job->config, sizeof(job->config));
    PostMessageW(job->target, WM_READY, 0, (LPARAM)job);
    return 0;
}

static void refresh(void)
{
    if (running) return;
    Job *job = calloc(1, sizeof(*job));
    if (!job) return;
    job->config = config;
    job->target = hud;
    running = job;
    uintptr_t thread = _beginthreadex(NULL, 0, collect_job, job, 0, NULL);
    if (thread) CloseHandle((HANDLE)thread);
    else {
        SecureZeroMemory(job, sizeof(*job));
        free(job);
        running = NULL;
    }
}

static void ready(Job *job)
{
    BOOL outdated = refresh_pending;
    running = NULL;
    refresh_pending = FALSE;
    if (!outdated) {
        snapshot = job->snapshot;
        update_balance_baseline(&deepseek_baseline, &snapshot);
        snapshot_save(&snapshot);
        update_tooltip();
        InvalidateRect(hud, NULL, FALSE);
    }
    free(job);
    if (outdated) refresh();
}

static void autostart(BOOL enable)
{
    wchar_t exe[MAX_PATH], command[MAX_PATH + 4];
    HKEY key;
    if (RegOpenKeyExW(HKEY_CURRENT_USER, L"Software\\Microsoft\\Windows\\CurrentVersion\\Run",
                     0, KEY_SET_VALUE, &key) != ERROR_SUCCESS) return;
    LONG result;
    if (enable && GetModuleFileNameW(NULL, exe, ARRAYSIZE(exe)) < ARRAYSIZE(exe) - 1 &&
        swprintf_s(command, ARRAYSIZE(command), L"\"%ls\"", exe) > 0) {
        result = RegSetValueExW(key, L"QuotaHUDNative", 0, REG_SZ, (const BYTE *)command,
                                (DWORD)((wcslen(command) + 1) * sizeof(wchar_t)));
    } else result = RegDeleteValueW(key, L"QuotaHUDNative");
    RegCloseKey(key);
    if (result != ERROR_SUCCESS && result != ERROR_FILE_NOT_FOUND) {
        MessageBoxW(settings ? settings : hud, L"无法更新开机自启。", L"Quota HUD", MB_OK | MB_ICONWARNING);
    }
}

static BOOL register_hotkey(void)
{
    UnregisterHotKey(hud, 1);
    wchar_t input[32], *context, *part;
    wcscpy_s(input, ARRAYSIZE(input), config.hotkey);
    UINT mods = MOD_NOREPEAT, key = 0;
    for (part = wcstok_s(input, L"+ ", &context); part; part = wcstok_s(NULL, L"+ ", &context)) {
        if (!_wcsicmp(part, L"Ctrl")) mods |= MOD_CONTROL;
        else if (!_wcsicmp(part, L"Alt")) mods |= MOD_ALT;
        else if (!_wcsicmp(part, L"Shift")) mods |= MOD_SHIFT;
        else if (!_wcsicmp(part, L"Win")) mods |= MOD_WIN;
        else if (part[0] && !part[1]) {
            wchar_t letter = *part >= L'a' && *part <= L'z' ? *part - L'a' + L'A' : *part;
            if ((letter >= L'A' && letter <= L'Z') || (letter >= L'0' && letter <= L'9')) key = letter;
        } else if (*part == L'F' || *part == L'f') {
            wchar_t *end;
            long f = wcstol(part + 1, &end, 10);
            if (!*end && f >= 1 && f <= 24) key = (UINT)(VK_F1 + f - 1);
        }
    }
    if (key && RegisterHotKey(hud, 1, mods, key)) return TRUE;
    static const UINT fallback[] = { 'Q', 'B', 'J', VK_F9 };
    for (size_t i = 0; i < ARRAYSIZE(fallback); ++i) {
        if (RegisterHotKey(hud, 1, MOD_NOREPEAT | MOD_CONTROL | MOD_ALT, fallback[i])) return FALSE;
    }
    return FALSE;
}

static HWND control(HWND parent, const wchar_t *kind, const wchar_t *text, DWORD style,
                    int x, int y, int width, int height, int id)
{
    HWND child = CreateWindowExW(0, kind, text, style | WS_VISIBLE | WS_CHILD,
                                 compact(x), compact(y), compact(x + width) - compact(x),
                                 compact(y + height) - compact(y), parent, (HMENU)(INT_PTR)id, instance, NULL);
    SendMessageW(child, WM_SETFONT, (WPARAM)font_settings, TRUE);
    return child;
}

static void field_row(HWND parent, const wchar_t *caption, const wchar_t *value,
                      int y, int id, int limit, DWORD style)
{
    control(parent, L"Static", caption, 0, 19, y + 3, 130, 23, 0);
    HWND edit = control(parent, L"Edit", value, WS_TABSTOP | ES_AUTOHSCROLL | style, 151, y, 264, 25, id);
    SendMessageW(edit, EM_SETLIMITTEXT, limit - 1, 0);
    SendMessageW(edit, EM_SETMARGINS, EC_LEFTMARGIN | EC_RIGHTMARGIN, MAKELPARAM(8, 8));
    RECT bounds;
    GetClientRect(edit, &bounds);
    HRGN region = CreateRoundRectRgn(0, 0, bounds.right + 1, bounds.bottom + 1, 10, 10);
    if (!SetWindowRgn(edit, region, TRUE)) DeleteObject(region);
}

static LRESULT CALLBACK checkbox_proc(HWND box, UINT message, WPARAM wp, LPARAM lp, UINT_PTR id, DWORD_PTR data)
{
    (void)data;
    if (message == WM_NCDESTROY) RemoveWindowSubclass(box, checkbox_proc, id);
    if (message == WM_PAINT) {
        PAINTSTRUCT ps;
        HDC dc = BeginPaint(box, &ps);
        RECT rect;
        GetClientRect(box, &rect);
        FillRect(dc, &rect, panel_brush);
        BOOL on = SendMessageW(box, BM_GETCHECK, 0, 0) == BST_CHECKED;
        int middle = rect.bottom / 2;
        RECT mark = { 1, middle - 8, 18, middle + 8 };
        rounded_box(dc, mark, 7, on ? chrome.accent : chrome.field, on ? chrome.accent : chrome.border);
        if (on) chrome_label(dc, font_settings, mark, L"✓", chrome.on_accent, DT_CENTER);
        wchar_t text[96];
        GetWindowTextW(box, text, ARRAYSIZE(text));
        rect.left = 24;
        chrome_label(dc, font_settings, rect, text, chrome.text, DT_LEFT);
        if (GetFocus() == box) DrawFocusRect(dc, &rect);
        EndPaint(box, &ps);
        return 0;
    }
    LRESULT result = DefSubclassProc(box, message, wp, lp);
    if (message == BM_SETCHECK || message == WM_LBUTTONUP || message == WM_KEYUP ||
        message == WM_SETFOCUS || message == WM_KILLFOCUS) InvalidateRect(box, NULL, FALSE);
    return result;
}

static void check_row(HWND parent, const wchar_t *caption, int x, int y, int width, int id, BOOL enabled)
{
    HWND box = control(parent, L"Button", caption, BS_AUTOCHECKBOX | WS_TABSTOP, x, y, width, 25, id);
    SetWindowSubclass(box, checkbox_proc, 1, 0);
    SendMessageW(box, BM_SETCHECK, enabled ? BST_CHECKED : BST_UNCHECKED, 0);
}

static void build_settings(HWND window)
{
    wchar_t value[32];
    control(window, L"Static", L"连接与额度", 0, 19, 15, 390, 22, 0);
    field_row(window, L"DeepSeek API Key", config.deepseek, 43, ID_DS, SECRET_SIZE, ES_PASSWORD);
    field_row(window, L"Codex Access Token", config.access, 77, ID_ACCESS, SECRET_SIZE, ES_PASSWORD);
    field_row(window, L"Codex Account ID", config.account, 111, ID_ACCOUNT, ACCOUNT_SIZE, 0);
    field_row(window, L"OpenAI Admin Key", config.admin, 145, ID_ADMIN, SECRET_SIZE, ES_PASSWORD);
    swprintf_s(value, ARRAYSIZE(value), L"%.2f", config.budget);
    field_row(window, L"每月预算（USD）", value, 179, ID_BUDGET, 32, 0);
    control(window, L"Static", L"Codex 凭据留空时，读取本机 Codex 登录。", 0, 19, 211, 390, 22, 0);
    swprintf_s(value, ARRAYSIZE(value), L"%d", config.interval);
    field_row(window, L"刷新间隔（秒）", value, 250, ID_INTERVAL, 7, ES_NUMBER);
    field_row(window, L"全局热键", config.hotkey, 284, ID_HOTKEY, ARRAYSIZE(config.hotkey), 0);
    check_row(window, L"窗口置顶", 19, 324, 164, ID_TOP, config.topmost);
    check_row(window, L"全屏时自动隐藏", 194, 324, 195, ID_FULL, config.fullscreen);
    check_row(window, L"跟随壁纸取色", 19, 356, 164, ID_ADAPT, config.adaptive);
    check_row(window, L"开机自启", 194, 356, 195, ID_START, config.autostart);
    control(window, L"Button", L"取消", BS_OWNERDRAW | WS_TABSTOP, 253, 396, 72, 34, IDCANCEL);
    control(window, L"Button", L"保存", BS_OWNERDRAW | WS_TABSTOP, 343, 396, 72, 34, IDOK);
}

static void save_settings(HWND window)
{
    Config next = config;
    wchar_t value[64], *end;
    GetDlgItemTextW(window, ID_BUDGET, value, ARRAYSIZE(value));
    next.budget = wcstod(value, &end);
    if (end == value || *end || !_finite(next.budget) || next.budget < 0 || next.budget > 100000) {
        MessageBoxW(window, L"预算请输入 0 到 100000 的数字。", L"Quota HUD", MB_OK | MB_ICONWARNING);
        return;
    }
    BOOL valid;
    UINT interval = GetDlgItemInt(window, ID_INTERVAL, &valid, FALSE);
    if (!valid || interval < 30 || interval > 86400) {
        MessageBoxW(window, L"刷新间隔请输入 30 到 86400 秒。", L"Quota HUD", MB_OK | MB_ICONWARNING);
        return;
    }
    next.interval = (int)interval;
    GetDlgItemTextW(window, ID_DS, next.deepseek, ARRAYSIZE(next.deepseek));
    GetDlgItemTextW(window, ID_ACCESS, next.access, ARRAYSIZE(next.access));
    GetDlgItemTextW(window, ID_ACCOUNT, next.account, ARRAYSIZE(next.account));
    GetDlgItemTextW(window, ID_ADMIN, next.admin, ARRAYSIZE(next.admin));
    GetDlgItemTextW(window, ID_HOTKEY, next.hotkey, ARRAYSIZE(next.hotkey));
    next.topmost = IsDlgButtonChecked(window, ID_TOP) == BST_CHECKED;
    next.fullscreen = IsDlgButtonChecked(window, ID_FULL) == BST_CHECKED;
    next.adaptive = IsDlgButtonChecked(window, ID_ADAPT) == BST_CHECKED;
    next.autostart = IsDlgButtonChecked(window, ID_START) == BST_CHECKED;
    if (!config_save(&next)) {
        SecureZeroMemory(&next, sizeof(next));
        MessageBoxW(window, L"无法保存配置。", L"Quota HUD", MB_OK | MB_ICONERROR);
        return;
    }
    BOOL start_changed = next.autostart != config.autostart, hotkey_changed = wcscmp(next.hotkey, config.hotkey) != 0;
    if (wcscmp(next.deepseek, config.deepseek)) {
        deepseek_baseline = (BalanceBaseline){ 0 };
        snapshot.balance_ok = FALSE;
        snapshot.has_delta = FALSE;
        wcscpy_s(snapshot.balance_note, ARRAYSIZE(snapshot.balance_note), L"等待刷新");
    }
    config = next;
    SecureZeroMemory(&next, sizeof(next));
    if (start_changed) autostart(config.autostart);
    if (hotkey_changed && !register_hotkey()) {
        MessageBoxW(window, L"所选热键无效或已被占用。程序会尝试备用热键，也可用托盘菜单。", L"Quota HUD", MB_OK | MB_ICONWARNING);
    }
    SetTimer(hud, T_REFRESH, config.interval * 1000u, NULL);
    recolor();
    position_hud();
    update_tooltip();
    if (running) refresh_pending = TRUE;
    else refresh();
    DestroyWindow(window);
    sync_visibility();
}

static LRESULT CALLBACK settings_proc(HWND window, UINT message, WPARAM wparam, LPARAM lparam)
{
    switch (message) {
    case WM_CREATE: build_settings(window); return 0;
    case WM_ERASEBKGND: {
        RECT rect;
        GetClientRect(window, &rect);
        FillRect((HDC)wparam, &rect, panel_brush);
        return 1;
    }
    case WM_CTLCOLORSTATIC:
        SetTextColor((HDC)wparam, chrome.text);
        SetBkColor((HDC)wparam, chrome.panel);
        return (LRESULT)panel_brush;
    case WM_CTLCOLOREDIT:
        SetTextColor((HDC)wparam, chrome.text);
        SetBkColor((HDC)wparam, chrome.field);
        return (LRESULT)field_brush;
    case WM_DRAWITEM: {
        const DRAWITEMSTRUCT *item = (const DRAWITEMSTRUCT *)lparam;
        if (item->CtlID != IDOK && item->CtlID != IDCANCEL) break;
        BOOL primary = item->CtlID == IDOK;
        COLORREF fill = primary ? chrome.accent : chrome.field;
        if (item->itemState & ODS_SELECTED) fill = mix(fill, chrome.text, 12);
        FillRect(item->hDC, &item->rcItem, panel_brush);
        rounded_box(item->hDC, item->rcItem, 16, fill, primary ? fill : chrome.border);
        chrome_label(item->hDC, font_settings, item->rcItem, primary ? L"保存" : L"取消",
                     primary ? chrome.on_accent : chrome.text, DT_CENTER);
        if (item->itemState & ODS_FOCUS) {
            RECT focus = item->rcItem;
            InflateRect(&focus, -5, -5);
            DrawFocusRect(item->hDC, &focus);
        }
        return TRUE;
    }
    case WM_COMMAND:
        if (LOWORD(wparam) == IDOK) { save_settings(window); return 0; }
        if (LOWORD(wparam) == IDCANCEL) { DestroyWindow(window); return 0; }
        break;
    case WM_CLOSE: DestroyWindow(window); return 0;
    case WM_DESTROY: settings = NULL; return 0;
    }
    return DefWindowProcW(window, message, wparam, lparam);
}

static void open_settings(BOOL visible)
{
    if (!settings) {
        DWORD style = WS_OVERLAPPED | WS_CAPTION | WS_SYSMENU;
        RECT size = { 0, 0, compact(434), compact(447) };
        AdjustWindowRectEx(&size, style, FALSE, WS_EX_CONTROLPARENT);
        DPI_AWARENESS_CONTEXT previous = SetThreadDpiAwarenessContext(DPI_AWARENESS_CONTEXT_UNAWARE_GDISCALED);
        settings = CreateWindowExW(WS_EX_CONTROLPARENT, L"QuotaHUDNativeSettings", L"Quota HUD · 设置",
                                   style, CW_USEDEFAULT, CW_USEDEFAULT, size.right - size.left, size.bottom - size.top,
                                   NULL, NULL, instance, NULL);
        if (previous) SetThreadDpiAwarenessContext(previous);
        if (!settings) return;
        SendMessageW(settings, DM_SETDEFID, IDOK, 0);
        style_frame(settings);
    }
    if (!visible) return;
    if (IsIconic(settings)) ShowWindow(settings, SW_RESTORE);
    RECT rect;
    MONITORINFO monitor = { .cbSize = sizeof(monitor) };
    if (!IsWindowVisible(settings) && GetWindowRect(settings, &rect) &&
        GetMonitorInfoW(MonitorFromWindow(hud, MONITOR_DEFAULTTONEAREST), &monitor)) {
        const RECT work = monitor.rcWork;
        int x = max(work.left, work.left + (work.right - work.left - (rect.right - rect.left)) / 2);
        int y = max(work.top, work.top + (work.bottom - work.top - (rect.bottom - rect.top)) / 2);
        SetWindowPos(settings, HWND_TOP, x, y, 0, 0, SWP_NOSIZE | SWP_SHOWWINDOW);
    } else {
        SetWindowPos(settings, HWND_TOP, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_SHOWWINDOW);
    }
    SetForegroundWindow(settings);
}

static void toggle_visibility(void)
{
    user_visible = !user_visible;
    sync_visibility();
}

static void schedule_config_save(void)
{
    config_dirty = TRUE;
    SetTimer(hud, T_SAVE, 350, NULL);
}

static void toggle_collapsed(void)
{
    config.collapsed = !config.collapsed;
    schedule_config_save();
    position_hud();
}

static void menu_command(UINT command)
{
    switch (command) {
    case CMD_SHOW: toggle_visibility(); break;
    case CMD_REFRESH: refresh(); break;
    case CMD_TOP:
        config.topmost = !config.topmost;
        schedule_config_save();
        position_hud();
        break;
    case CMD_ADAPT:
        config.adaptive = !config.adaptive;
        schedule_config_save();
        recolor();
        break;
    case CMD_RECOLOR: recolor(); break;
    case CMD_SETTINGS: open_settings(TRUE); break;
    case CMD_COLLAPSE: toggle_collapsed(); break;
    case CMD_EXIT: DestroyWindow(hud); break;
    }
}

static const UINT menu_ids[] = { CMD_SHOW, CMD_REFRESH, CMD_TOP, CMD_ADAPT, CMD_RECOLOR, CMD_COLLAPSE, CMD_SETTINGS, CMD_EXIT };
static int menu_selection = -1;
static HFONT menu_font;

static int menu_dip(HWND window, int value)
{
    return compact_dpi(value, GetDpiForWindow(window));
}

static RECT menu_row(HWND window, int index)
{
    int y = 5 + index * 26 + (index >= 6 ? 6 : 0);
    return (RECT){ menu_dip(window, 5), menu_dip(window, y),
                   menu_dip(window, 177), menu_dip(window, y + 25) };
}

static int menu_hit(HWND window, LPARAM location)
{
    POINT point = { GET_X_LPARAM(location), GET_Y_LPARAM(location) };
    for (int i = 0; i < ARRAYSIZE(menu_ids); ++i) {
        RECT row = menu_row(window, i);
        if (PtInRect(&row, point)) return i;
    }
    return -1;
}

static void select_menu(HWND window, int index)
{
    if (index < 0 || index >= ARRAYSIZE(menu_ids)) return;
    DestroyWindow(window);
    PostMessageW(hud, WM_MENU_SELECT, menu_ids[index], 0);
}

static LRESULT CALLBACK menu_proc(HWND window, UINT message, WPARAM wparam, LPARAM lparam)
{
    switch (message) {
    case WM_ERASEBKGND: return 1;
    case WM_PAINT: {
        PAINTSTRUCT ps;
        HDC dc = BeginPaint(window, &ps);
        RECT rect;
        GetClientRect(window, &rect);
        FillRect(dc, &rect, panel_brush);
        rounded_box(dc, rect, menu_dip(window, 22), chrome.panel, chrome.border);
        const wchar_t *labels[] = { user_visible ? L"隐藏悬浮窗" : L"显示悬浮窗", L"立即刷新", L"窗口置顶",
            L"跟随壁纸取色", L"重新取色", config.collapsed ? L"展开悬浮窗" : L"收起悬浮窗", L"设置…", L"退出" };
        for (int i = 0; i < ARRAYSIZE(menu_ids); ++i) {
            RECT row = menu_row(window, i);
            if (i == menu_selection) rounded_box(dc, row, menu_dip(window, 9), chrome.selected, chrome.selected);
            row.left += menu_dip(window, 24);
            chrome_label(dc, menu_font, row, labels[i], chrome.text, DT_LEFT);
            if ((i == 2 && config.topmost) || (i == 3 && config.adaptive)) {
                row.right = row.left;
                row.left -= menu_dip(window, 23);
                chrome_label(dc, menu_font, row, L"✓", chrome.accent, DT_CENTER);
            }
        }
        RECT line = { menu_dip(window, 12), menu_dip(window, 164), menu_dip(window, 170), menu_dip(window, 164) + 1 };
        HBRUSH separator = CreateSolidBrush(chrome.border);
        FillRect(dc, &line, separator);
        DeleteObject(separator);
        EndPaint(window, &ps);
        return 0;
    }
    case WM_MOUSEMOVE: {
        int item = menu_hit(window, lparam);
        if (item != menu_selection) {
            menu_selection = item;
            InvalidateRect(window, NULL, FALSE);
        }
        return 0;
    }
    case WM_LBUTTONUP: select_menu(window, menu_hit(window, lparam)); return 0;
    case WM_ACTIVATE:
        if (LOWORD(wparam) == WA_INACTIVE) PostMessageW(window, WM_CLOSE, 0, 0);
        return 0;
    case WM_KEYDOWN:
        switch (wparam) {
        case VK_ESCAPE: DestroyWindow(window); return 0;
        case VK_RETURN:
        case VK_SPACE: select_menu(window, menu_selection); return 0;
        case VK_HOME: menu_selection = 0; break;
        case VK_END: menu_selection = ARRAYSIZE(menu_ids) - 1; break;
        case VK_UP: menu_selection = menu_selection <= 0 ? ARRAYSIZE(menu_ids) - 1 : menu_selection - 1; break;
        case VK_DOWN: menu_selection = (menu_selection + 1) % ARRAYSIZE(menu_ids); break;
        default: return 0;
        }
        InvalidateRect(window, NULL, FALSE);
        return 0;
    case WM_DESTROY:
        DeleteObject(menu_font);
        menu_font = NULL;
        popup = NULL;
        return 0;
    }
    return DefWindowProcW(window, message, wparam, lparam);
}

static void menu(POINT point, BOOL visible)
{
    if (popup) DestroyWindow(popup);
    apply_system_theme();
    popup = CreateWindowExW(WS_EX_TOOLWINDOW | WS_EX_TOPMOST, L"QuotaHUDNativeMenu", L"Quota HUD · 菜单",
                           WS_POPUP, point.x, point.y, 1, 1, hud, NULL, instance, NULL);
    if (!popup) return;
    menu_selection = -1;
    menu_font = make_font(MulDiv(12, GetDpiForWindow(popup), USER_DEFAULT_SCREEN_DPI), FW_MEDIUM, 0);
    int width = menu_dip(popup, 182), height = menu_dip(popup, 224), radius = menu_dip(popup, 16);
    MONITORINFO monitor = { .cbSize = sizeof(monitor) };
    if (GetMonitorInfoW(MonitorFromPoint(point, MONITOR_DEFAULTTONEAREST), &monitor)) {
        RECT work = monitor.rcWork;
        point.x = max(work.left, min(point.x, work.right - width));
        point.y = max(work.top, point.y + height > work.bottom ? point.y - height : point.y);
        point.y = min(point.y, max(work.top, work.bottom - height));
    }
    HRGN shape = CreateRoundRectRgn(0, 0, width + 1, height + 1, radius, radius);
    if (!SetWindowRgn(popup, shape, FALSE)) DeleteObject(shape);
    SetWindowPos(popup, HWND_TOPMOST, point.x, point.y, width, height, SWP_NOACTIVATE);
    if (visible) {
        ShowWindow(popup, SW_SHOW);
        SetForegroundWindow(popup);
        SetFocus(popup);
    }
}

static void add_tray(void)
{
    icon = (NOTIFYICONDATAW){ .cbSize = sizeof(icon), .hWnd = hud, .uID = 1,
        .uFlags = NIF_MESSAGE | NIF_ICON | NIF_TIP, .uCallbackMessage = WM_TRAY,
        .hIcon = LoadIconW(NULL, IDI_INFORMATION), .szTip = L"Quota HUD · 额度监控" };
    Shell_NotifyIconW(NIM_ADD, &icon);
}

static LRESULT CALLBACK hud_proc(HWND window, UINT message, WPARAM wparam, LPARAM lparam)
{
    if (message == taskbar_created && taskbar_created) { add_tray(); return 0; }
    switch (message) {
    case WM_PAINT: {
        PAINTSTRUCT ps;
        BeginPaint(window, &ps);
        EndPaint(window, &ps);
        render_layer(window, FALSE);
        return 0;
    }
    case WM_ERASEBKGND: return 1;
    case WM_LBUTTONDOWN:
        if (config.collapsed) break;
        GetCursorPos(&mouse_start);
        RECT current;
        GetWindowRect(window, &current);
        window_start = (POINT){ current.left, current.top };
        moving = TRUE;
        sizing = FALSE;
        SetCapture(window);
        return 0;
    case WM_MOUSEMOVE: {
        if (moving && GetCapture() == window) {
            POINT now;
            GetCursorPos(&now);
            int dx = now.x - mouse_start.x, dy = now.y - mouse_start.y;
            if (sizing || abs(dx) > 3 || abs(dy) > 3) {
                SetWindowPos(window, NULL, window_start.x + dx, window_start.y + dy, 0, 0,
                             SWP_NOSIZE | SWP_NOZORDER | SWP_NOACTIVATE);
                sizing = TRUE;
            }
        }
        return 0;
    }
    case WM_LBUTTONDBLCLK:
        if (!config.collapsed) {
            moving = sizing = FALSE;
            toggle_collapsed();
            SetCapture(window);
            moving = TRUE;
        }
        return 0;
    case WM_LBUTTONUP:
        if (config.collapsed && !moving) toggle_collapsed();
        if (moving && sizing) {
            RECT rect;
            GetWindowRect(window, &rect);
            config.x = rect.left;
            config.y = rect.top;
            config.placed = TRUE;
            position_hud();
            schedule_config_save();
        }
        moving = sizing = FALSE;
        if (GetCapture() == window) ReleaseCapture();
        return 0;
    case WM_CAPTURECHANGED: moving = sizing = FALSE; return 0;
    case WM_CONTEXTMENU: {
        POINT p;
        GetCursorPos(&p);
        menu(p, TRUE);
        return 0;
    }
    case WM_TRAY:
        if (lparam == WM_LBUTTONUP) toggle_visibility();
        else if (lparam == WM_RBUTTONUP) {
            POINT p;
            GetCursorPos(&p);
            menu(p, TRUE);
        }
        return 0;
    case WM_HOTKEY: toggle_visibility(); return 0;
    case WM_TIMER:
        if (wparam == T_REFRESH) refresh();
        else if (wparam == T_FULLSCREEN) sync_visibility();
        else if (wparam == T_SAVE) {
            KillTimer(window, T_SAVE);
            if (config_dirty && config_save(&config)) config_dirty = FALSE;
        }
        else if (wparam == T_CLOCK) {
            if (theme_changed) recolor();
            time_t minute = time(NULL) / 60;
            if (minute != last_painted_minute && snapshot.source == CODEX && snapshot.allowance_ok) {
                last_painted_minute = minute;
                update_tooltip();
                InvalidateRect(window, NULL, FALSE);
            }
        }
        return 0;
    case WM_SETTINGCHANGE:
    case WM_THEMECHANGED:
        apply_system_theme();
        theme_changed = TRUE;
        return 0;
    case WM_DISPLAYCHANGE: position_hud(); return 0;
    case WM_DPICHANGED: {
        hud_dpi = HIWORD(wparam);
        const RECT *suggested = (const RECT *)lparam;
        SetWindowPos(window, NULL, suggested->left, suggested->top, suggested->right - suggested->left,
                     suggested->bottom - suggested->top, SWP_NOACTIVATE | SWP_NOZORDER);
        if (!moving) PostMessageW(window, WM_DISPLAYCHANGE, 0, 0);
        return 0;
    }
    case WM_READY: ready((Job *)lparam); return 0;
    case WM_MENU_SELECT: menu_command((UINT)wparam); return 0;
    case WM_CLOSE: user_visible = FALSE; sync_visibility(); return 0;
    case WM_DESTROY:
        if (config_dirty) config_save(&config);
        if (popup) DestroyWindow(popup);
        Shell_NotifyIconW(NIM_DELETE, &icon);
        UnregisterHotKey(window, 1);
        if (settings) DestroyWindow(settings);
        PostQuitMessage(0);
        return 0;
    }
    return DefWindowProcW(window, message, wparam, lparam);
}

static BOOL init_ui(BOOL smoke)
{
    INITCOMMONCONTROLSEX needed = { sizeof(needed), ICC_WIN95_CLASSES };
    InitCommonControlsEx(&needed);
    WNDCLASSW hud_class = { .style = CS_DBLCLKS, .lpfnWndProc = hud_proc, .hInstance = instance,
        .hCursor = LoadCursorW(NULL, IDC_ARROW), .lpszClassName = L"QuotaHUDNative" };
    WNDCLASSW settings_class = { .lpfnWndProc = settings_proc, .hInstance = instance,
        .hCursor = hud_class.hCursor, .hbrBackground = (HBRUSH)(COLOR_BTNFACE + 1),
        .lpszClassName = L"QuotaHUDNativeSettings" };
    WNDCLASSW menu_class = { .style = CS_DROPSHADOW, .lpfnWndProc = menu_proc, .hInstance = instance,
        .hCursor = hud_class.hCursor, .lpszClassName = L"QuotaHUDNativeMenu" };
    if (!RegisterClassW(&hud_class) || !RegisterClassW(&settings_class) || !RegisterClassW(&menu_class)) return FALSE;
    if (!text_renderer_init()) return FALSE;
    font_settings = make_font(13, FW_MEDIUM, 0);
    apply_system_theme();
    recolor();
    taskbar_created = RegisterWindowMessageW(L"TaskbarCreated");
    hud = CreateWindowExW(WS_EX_TOOLWINDOW | WS_EX_LAYERED, hud_class.lpszClassName, L"Quota HUD · C",
                          WS_POPUP, 0, 0, HUD_WIDTH, HUD_HEIGHT, NULL, NULL, instance, NULL);
    if (!hud) return FALSE;
    hud_dpi = GetDpiForWindow(hud);
    tooltip = CreateWindowExW(WS_EX_TOPMOST, TOOLTIPS_CLASSW, NULL, WS_POPUP | TTS_ALWAYSTIP | TTS_NOPREFIX,
                             CW_USEDEFAULT, CW_USEDEFAULT, CW_USEDEFAULT, CW_USEDEFAULT, hud, NULL, instance, NULL);
    SendMessageW(tooltip, WM_SETFONT, (WPARAM)font_settings, FALSE);
    SendMessageW(tooltip, TTM_SETMAXTIPWIDTH, 0, 390);
    TTTOOLINFOW tool = { .cbSize = sizeof(tool), .uFlags = TTF_IDISHWND | TTF_SUBCLASS,
                        .hwnd = hud, .uId = (UINT_PTR)hud, .lpszText = tooltip_text };
    SendMessageW(tooltip, TTM_ADDTOOLW, 0, (LPARAM)&tool);
    position_hud();
    update_tooltip();
    if (!smoke) {
        add_tray();
        register_hotkey();
        SetTimer(hud, T_REFRESH, config.interval * 1000u, NULL);
        SetTimer(hud, T_FULLSCREEN, 700, NULL);
        SetTimer(hud, T_CLOCK, 12000, NULL);
    }
    return TRUE;
}

int WINAPI wWinMain(HINSTANCE app, HINSTANCE previous, PWSTR command, int show)
{
    (void)previous;
    (void)show;
    instance = app;
    SetProcessDpiAwarenessContext(DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2);
    BOOL require_gpu = !wcscmp(command, L"--smoke-test-gpu");
    BOOL smoke = require_gpu || !wcscmp(command, L"--smoke-test");
    HANDLE lock = CreateMutexW(NULL, FALSE, smoke ? L"Local\\QuotaHUDNativeSmoke" : L"Local\\QuotaHUDNative");
    if (!lock) return 1;
    if (GetLastError() == ERROR_ALREADY_EXISTS) { CloseHandle(lock); return 0; }
    HRESULT com = CoInitializeEx(NULL, COINIT_APARTMENTTHREADED);
    if (!data_init()) {
        if (!smoke) MessageBoxW(NULL, L"无法初始化本机数据目录。", L"Quota HUD", MB_OK | MB_ICONERROR);
        return 1;
    }
    config_load(&config);
    snapshot_load(&snapshot);
    if (!init_ui(smoke)) return 1;
    int result = 0;
    if (smoke) {
        RECT expanded, collapsed;
        snapshot.balance_ok = TRUE;
        snapshot.balance = 100;
        wcscpy_s(snapshot.currency, ARRAYSIZE(snapshot.currency), L"CNY");
        update_balance_baseline(&deepseek_baseline, &snapshot);
        snapshot.balance = 73;
        snapshot.has_delta = TRUE;
        snapshot.delta = -0.45;
        snapshot.source = CODEX;
        snapshot.allowance_ok = TRUE;
        wcscpy_s(snapshot.plan, ARRAYSIZE(snapshot.plan), L"plus");
        snapshot.short_limit = (Limit){ TRUE, 10, time(NULL) + 7200 };
        snapshot.weekly = (Limit){ TRUE, 100, time(NULL) + 86400 };
        config.collapsed = FALSE;
        position_hud();
        GetWindowRect(hud, &expanded);
        BOOL text_ok = render_layer(hud, TRUE);
        BOOL was_gpu = text_renderer_use_software();
        text_ok = text_ok && (!require_gpu || was_gpu) && render_layer(hud, TRUE);
        SetWindowPos(hud, NULL, 0, 0, compact_dpi(HUD_WIDTH, 120), compact_dpi(HUD_HEIGHT, 120),
                     SWP_NOMOVE | SWP_NOACTIVATE | SWP_NOZORDER);
        text_ok = text_ok && render_layer(hud, TRUE);
        config.collapsed = TRUE;
        position_hud();
        GetWindowRect(hud, &collapsed);
        open_settings(FALSE);
        menu((POINT){ expanded.left, expanded.top }, FALSE);
        apply_chrome_theme(FALSE);
        COLORREF light_panel = chrome.panel;
        apply_chrome_theme(TRUE);
        BOOL theme_ok = panel_brush && field_brush && light_panel != chrome.panel && chrome_dark;
        apply_system_theme();
        BOOL menu_ok = popup && menu_hit(popup, MAKELPARAM(menu_dip(popup, 20), menu_dip(popup, 16))) == 0 &&
                       menu_hit(popup, MAKELPARAM(menu_dip(popup, 20), menu_dip(popup, 164))) == -1;
        if (popup) DestroyWindow(popup);
        result = !settings || expanded.right - expanded.left != compact_dpi(HUD_WIDTH, hud_dpi) ||
                 collapsed.right - collapsed.left != compact_dpi(STRIP_WIDTH, hud_dpi) ||
                 !GetDlgItem(settings, ID_DS) || !menu_ok || !theme_ok || !text_ok || !render_layer(hud, FALSE) ||
                 over_glass(0, 0xFFFFFF, RGB(0, 0, 0), GLASS_ALPHA) != ((DWORD)GLASS_ALPHA << 24) ||
                 over_glass(0xEEEEEE, 0xEEEEEE, RGB(0, 0, 0), GLASS_ALPHA) != 0xFFEEEEEE ||
                 coverage(4.5, 8.5, HUD_WIDTH, HUD_HEIGHT, HUD_RADIUS, 0, FALSE) != 0 ||
                 coverage(19.5, 15.5, HUD_WIDTH, HUD_HEIGHT, HUD_RADIUS, 0, FALSE) != 255;
        DestroyWindow(hud);
    } else {
        sync_visibility();
        refresh();
        MSG msg;
        BOOL status;
        while ((status = GetMessageW(&msg, NULL, 0, 0)) > 0) {
            if (!settings || !IsDialogMessageW(settings, &msg)) {
                TranslateMessage(&msg);
                DispatchMessageW(&msg);
            }
        }
        result = status < 0 ? 1 : (int)msg.wParam;
    }
    DeleteObject(font_settings);
    DeleteObject(panel_brush);
    DeleteObject(field_brush);
    text_renderer_close();
    CloseHandle(lock);
    if (SUCCEEDED(com)) CoUninitialize();
    return result;
}
