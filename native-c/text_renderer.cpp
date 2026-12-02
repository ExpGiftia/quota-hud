#include "text_renderer.h"
#include <d2d1.h>
#include <dwrite.h>
#include <d3d11.h>
#include <cstring>
#include <wrl/client.h>
#include <cwchar>
#include <cmath>
#include <initializer_list>

using Microsoft::WRL::ComPtr;

static ComPtr<ID2D1Factory> drawing;
static ComPtr<ID2D1RenderTarget> target;
static ComPtr<ID2D1DCRenderTarget> software_target;
static ComPtr<ID3D11Device> device;
static ComPtr<ID3D11DeviceContext> context;
static ComPtr<ID3D11Texture2D> surface, readback;
static UINT surface_width, surface_height;
static bool software;
static ComPtr<IDWriteRenderingParams> text_params;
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

    ComPtr<IDWriteRenderingParams> defaults;
    if (SUCCEEDED(writing->CreateRenderingParams(&defaults))) {
        writing->CreateCustomRenderingParams(defaults->GetGamma(), defaults->GetEnhancedContrast(), 0,
            DWRITE_PIXEL_GEOMETRY_FLAT, DWRITE_RENDERING_MODE_GDI_NATURAL, &text_params);
    }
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

static void reset_surface()
{
    brush.Reset();
    target.Reset();
    software_target.Reset();
    readback.Reset();
    surface.Reset();
}

BOOL text_renderer_use_software(void)
{
    bool changed = !software;
    software = true;
    reset_surface();
    context.Reset();
    device.Reset();
    return changed;
}

void text_renderer_close(void)
{
    text_renderer_use_software();
    text_params.Reset();
    for (auto &format : formats) format.Reset();
    writing.Reset();
    drawing.Reset();
}

static bool create_gpu_target(UINT width, UINT height)
{
    if (!device && FAILED(D3D11CreateDevice(nullptr, D3D_DRIVER_TYPE_HARDWARE, nullptr,
        D3D11_CREATE_DEVICE_BGRA_SUPPORT, nullptr, 0, D3D11_SDK_VERSION, &device, nullptr, &context))) return false;
    D3D11_TEXTURE2D_DESC desc{};
    desc.Width = width;
    desc.Height = height;
    desc.MipLevels = desc.ArraySize = desc.SampleDesc.Count = 1;
    desc.Format = DXGI_FORMAT_B8G8R8A8_UNORM;
    desc.BindFlags = D3D11_BIND_RENDER_TARGET | D3D11_BIND_SHADER_RESOURCE;
    if (FAILED(device->CreateTexture2D(&desc, nullptr, &surface))) return false;
    desc.Usage = D3D11_USAGE_STAGING;
    desc.BindFlags = 0;
    desc.CPUAccessFlags = D3D11_CPU_ACCESS_READ;
    if (FAILED(device->CreateTexture2D(&desc, nullptr, &readback))) return false;
    ComPtr<IDXGISurface> dxgi;
    auto props = D2D1::RenderTargetProperties(D2D1_RENDER_TARGET_TYPE_HARDWARE,
        D2D1::PixelFormat(desc.Format, D2D1_ALPHA_MODE_IGNORE));
    return SUCCEEDED(surface.As(&dxgi)) &&
           SUCCEEDED(drawing->CreateDxgiSurfaceRenderTarget(dxgi.Get(), &props, &target));
}

BOOL text_renderer_begin(HDC dc, int width, int height, int logical_width, int logical_height, BOOL white)
{
    if (!software && (surface_width != (UINT)width || surface_height != (UINT)height)) reset_surface();
    if (!target) {
        if (software) {
            auto props = D2D1::RenderTargetProperties(D2D1_RENDER_TARGET_TYPE_SOFTWARE,
                D2D1::PixelFormat(DXGI_FORMAT_B8G8R8A8_UNORM, D2D1_ALPHA_MODE_IGNORE));
            if (FAILED(drawing->CreateDCRenderTarget(&props, &software_target))) return FALSE;
            target = software_target;
        } else if (!create_gpu_target(width, height)) return FALSE;
        surface_width = width;
        surface_height = height;
        if (FAILED(target->CreateSolidColorBrush(D2D1::ColorF(D2D1::ColorF::Black), &brush))) return FALSE;
        target->SetAntialiasMode(D2D1_ANTIALIAS_MODE_PER_PRIMITIVE);
        target->SetTextAntialiasMode(D2D1_TEXT_ANTIALIAS_MODE_GRAYSCALE);
        if (text_params) target->SetTextRenderingParams(text_params.Get());
    }
    RECT bounds = { 0, 0, width, height };
    if (software && FAILED(software_target->BindDC(dc, &bounds))) return FALSE;
    target->SetDpi(96.0f * width / logical_width, 96.0f * height / logical_height);
    target->BeginDraw();
    target->Clear(D2D1::ColorF(white ? D2D1::ColorF::White : D2D1::ColorF::Black));
    return TRUE;
}

BOOL text_renderer_end(DWORD *pixels)
{
    if (FAILED(target->EndDraw())) return FALSE;
    if (software) return TRUE;
    context->CopyResource(readback.Get(), surface.Get());
    D3D11_MAPPED_SUBRESOURCE mapped{};
    if (FAILED(context->Map(readback.Get(), 0, D3D11_MAP_READ, 0, &mapped))) return FALSE;
    const BYTE *rows = static_cast<const BYTE *>(mapped.pData);
    for (UINT y = 0; y < surface_height; ++y) {
        std::memcpy(pixels + y * surface_width, rows + y * mapped.RowPitch, surface_width * sizeof(DWORD));
    }
    context->Unmap(readback.Get(), 0);
    return TRUE;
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
                     rectangle(left, top, right, bottom), brush.Get(), D2D1_DRAW_TEXT_OPTIONS_CLIP, DWRITE_MEASURING_MODE_GDI_NATURAL);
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
