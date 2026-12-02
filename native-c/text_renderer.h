#ifndef TEXT_RENDERER_H
#define TEXT_RENDERER_H

#include <windows.h>

#ifdef __cplusplus
extern "C" {
#endif

typedef enum { HUD_DETAIL, HUD_HEADING, HUD_BALANCE, HUD_RING, HUD_BALANCE_SMALL, HUD_META } HudText;

BOOL text_renderer_init(void);
void text_renderer_close(void);
BOOL text_renderer_begin(HDC dc, int width, int height, int logical_width, int logical_height, BOOL white);
BOOL text_renderer_end(DWORD *pixels);
BOOL text_renderer_use_software(void);
void text_renderer_label(HudText style, COLORREF color, int left, int top, int right, int bottom,
                         const wchar_t *text, UINT alignment);
void text_renderer_fill(COLORREF color, int x, int y, int width, int height, float radius);
void text_renderer_vertical(COLORREF color, int width, int height, const wchar_t *text);
void text_renderer_ring(float x, float y, COLORREF track, COLORREF fill, float fraction);

#ifdef __cplusplus
}
#endif

#endif
