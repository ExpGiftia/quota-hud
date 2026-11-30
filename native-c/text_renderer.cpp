#include "text_renderer.h"
#include <d2d1.h>
#include <dwrite.h>
#include <wrl/client.h>
#include <cwchar>
#include <cmath>
#include <initializer_list>

using Microsoft::WRL::ComPtr;

static ComPtr<ID2D1Factory> drawing;
static ComPtr<ID2D1DCRenderTarget> target;
static ComPtr<ID2D1SolidColorBrush> brush;
static ComPtr<IDWriteFactory> writing;
static ComPtr<IDWriteTextFormat> formats[HUD_META + 1];

static D2D1_COLOR_F color_value(COLORREF color)
{
    return D2D1::ColorF(GetRValue(color) / 255.0f, GetGValue(color) / 255.0f, GetBValue(color) / 255.0f);
}

BOOL text_renderer_init(void)
{
    if (FAILED(D2D1CreateFactory(D2D1_FACTORY_TYPE_SINGLE_THREADED, drawing.GetAddressOf())) ||
        FAILED(DWriteCreateFactory(DWRITE_FACTORY_TYPE_SHARED, __uuidof(IDWriteFactory),
                                   reinterpret_cast<IUnknown **>(writing.GetAddressOf())))) return FALSE;

    ComPtr<IDWriteFontCollection> fonts;
    if (FAILED(writing->GetSystemFontCollection(&fonts))) return FALSE;
    const wchar_t *family = L"Segoe UI";
    for (const wchar_t *candidate : { L"Source Han Sans CN", L"Source Han Sans SC", L"Microsoft YaHei UI" }) {
        UINT32 index;
        BOOL found;
        if (SUCCEEDED(fonts->FindFamilyName(candidate, &index, &found)) && found) {
            family = candidate;
            break;
        }
    }

    const float sizes[] = { 13, 13, 27, 11, 20, 12 };
    const DWRITE_FONT_WEIGHT weights[] = { DWRITE_FONT_WEIGHT_MEDIUM, DWRITE_FONT_WEIGHT_BOLD,
        DWRITE_FONT_WEIGHT_BOLD, DWRITE_FONT_WEIGHT_BOLD, DWRITE_FONT_WEIGHT_BOLD, DWRITE_FONT_WEIGHT_NORMAL };
    DWRITE_TRIMMING trimming = { DWRITE_TRIMMING_GRANULARITY_CHARACTER, 0, 0 };
    for (size_t i = 0; i < ARRAYSIZE(formats); ++i) {
        ComPtr<IDWriteInlineObject> ellipsis;
        if (FAILED(writing->CreateTextFormat(family, fonts.Get(), weights[i], DWRITE_FONT_STYLE_NORMAL,
                                             DWRITE_FONT_STRETCH_NORMAL, sizes[i], L"zh-CN", &formats[i]))) return FALSE;
        formats[i]->SetWordWrapping(DWRITE_WORD_WRAPPING_NO_WRAP);
        formats[i]->SetParagraphAlignment(DWRITE_PARAGRAPH_ALIGNMENT_CENTER);
        if (FAILED(writing->CreateEllipsisTrimmingSign(formats[i].Get(), &ellipsis))) return FALSE;
        formats[i]->SetTrimming(&trimming, ellipsis.Get());
    }
    return TRUE;
}

void text_renderer_close(void)
{
    brush.Reset();
    target.Reset();
    for (auto &format : formats) format.Reset();
    writing.Reset();
    drawing.Reset();
}

BOOL text_renderer_begin(HDC dc, int width, int height, int logical_width, int logical_height, BOOL white)
{
    if (!target) {
        auto properties = D2D1::RenderTargetProperties(D2D1_RENDER_TARGET_TYPE_DEFAULT,
            D2D1::PixelFormat(DXGI_FORMAT_B8G8R8A8_UNORM, D2D1_ALPHA_MODE_IGNORE));
        if (FAILED(drawing->CreateDCRenderTarget(&properties, &target))) return FALSE;
        if (FAILED(target->CreateSolidColorBrush(D2D1::ColorF(D2D1::ColorF::Black), &brush))) {
            target.Reset();
            return FALSE;
        }
        target->SetTextAntialiasMode(D2D1_TEXT_ANTIALIAS_MODE_GRAYSCALE);
    }
    RECT bounds = { 0, 0, width, height };
    if (FAILED(target->BindDC(dc, &bounds))) return FALSE;
    target->SetDpi(96.0f * static_cast<float>(width) / static_cast<float>(logical_width),
                   96.0f * static_cast<float>(height) / static_cast<float>(logical_height));
    target->BeginDraw();
    target->Clear(D2D1::ColorF(white ? D2D1::ColorF::White : D2D1::ColorF::Black));
    return TRUE;
}

BOOL text_renderer_end(void)
{
    if (SUCCEEDED(target->EndDraw())) return TRUE;
    brush.Reset();
    target.Reset();
    return FALSE;
}

static D2D1_RECT_F rectangle(int left, int top, int right, int bottom)
{
    return D2D1::RectF(static_cast<float>(left), static_cast<float>(top),
                       static_cast<float>(right), static_cast<float>(bottom));
}

void text_renderer_label(HudText style, COLORREF color, int left, int top, int right, int bottom,
                         const wchar_t *text, UINT alignment)
{
    IDWriteTextFormat *format = formats[style].Get();
    format->SetTextAlignment(alignment == DT_RIGHT ? DWRITE_TEXT_ALIGNMENT_TRAILING :
                             alignment == DT_CENTER ? DWRITE_TEXT_ALIGNMENT_CENTER : DWRITE_TEXT_ALIGNMENT_LEADING);
    brush->SetColor(color_value(color));
    target->DrawText(text, static_cast<UINT32>(std::wcslen(text)), format,
                     rectangle(left, top, right, bottom), brush.Get(), D2D1_DRAW_TEXT_OPTIONS_CLIP);
}

void text_renderer_fill(COLORREF color, int x, int y, int width, int height, float radius)
{
    brush->SetColor(color_value(color));
    target->FillRoundedRectangle(D2D1::RoundedRect(rectangle(x, y, x + width, y + height), radius, radius),
                                 brush.Get());
}

void text_renderer_vertical(COLORREF color, int width, int height, const wchar_t *text)
{
    target->SetTransform(D2D1::Matrix3x2F(0, -1, 1, 0, 0, static_cast<float>(height)));
    text_renderer_label(HUD_DETAIL, color, 8, 0, height - 27, width,
                        text, DT_CENTER);
    target->SetTransform(D2D1::Matrix3x2F::Identity());
}

void text_renderer_ring(float x, float y, COLORREF track, COLORREF fill, float fraction)
{
    constexpr float radius = 16, stroke = 2.5f;
    auto circle = D2D1::Ellipse(D2D1::Point2F(x, y), radius, radius);
    brush->SetColor(color_value(track));
    target->DrawEllipse(circle, brush.Get(), stroke);
    if (fraction <= 0) return;
    brush->SetColor(color_value(fill));
    if (fraction >= 1) {
        target->DrawEllipse(circle, brush.Get(), stroke);
        return;
    }
    ComPtr<ID2D1PathGeometry> path;
    ComPtr<ID2D1GeometrySink> sink;
    if (FAILED(drawing->CreatePathGeometry(&path)) || FAILED(path->Open(&sink))) return;
    const float angle = fraction * 6.283185307f;
    sink->BeginFigure(D2D1::Point2F(x, y - radius), D2D1_FIGURE_BEGIN_HOLLOW);
    sink->AddArc(D2D1::ArcSegment(D2D1::Point2F(x + radius * std::sin(angle), y - radius * std::cos(angle)),
                                D2D1::SizeF(radius, radius), 0, D2D1_SWEEP_DIRECTION_CLOCKWISE,
                                fraction > 0.5f ? D2D1_ARC_SIZE_LARGE : D2D1_ARC_SIZE_SMALL));
    sink->EndFigure(D2D1_FIGURE_END_OPEN);
    if (SUCCEEDED(sink->Close())) target->DrawGeometry(path.Get(), brush.Get(), stroke);
}
