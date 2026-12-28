/* edges.c — do multisampled edges stay in their tile of a texture atlas?
 *
 * Draws a wall of blocks as Minecraft does with anti-aliasing on: Direct3D 11,
 * 4 samples, every face showing the same grey tile of an atlas whose
 * neighbours are yellow beside it and black above and below. An edge pixel is
 * shaded for a sample inside the face when the shader asks for "centroid", and
 * for the pixel's centre, which may be outside, when it does not. Prints how
 * many pixels took a neighbour's colour, both ways. (#534)
 *
 * Exit status: 0 when only the shader without "centroid" has any, 1 when the
 * one with it does too, 2 when the picture proves nothing.
 */
#define COBJMACROS
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <d3d11.h>
#include <d3dcompiler.h>
#include <math.h>
#include <stdio.h>
#include <stdlib.h>

#define CHECK( call ) do { HRESULT hr_ = (call); if (FAILED(hr_)) { \
        printf( "%s = %#lx\n", #call, (unsigned long)hr_ ); ExitProcess( 2 ); } } while (0)
#define SIZE 512
#define ATLAS 1024
#define TILE 16
#define BLOCKS 40
#define GREY 100

/* What the game's block shader does with the atlas (RenderChunk): the
 * coordinate comes in 15 bits and one that says which way is inwards. */
static const char source[] =
    "struct V { float4 pos : SV_Position; float4 light : COLOR0; ATLAS float2 uv : TEXCOORD0; };\n"
    "Texture2D atlas : register(t0); SamplerState clamped : register(s0);\n"
    "V vs( float4 pos : POSITION, float2 packed : TEXCOORD0, float2 inwards : TEXCOORD1 )\n"
    "{ V o; o.pos = pos; o.light = 1; o.uv = packed + inwards / 32768.0; return o; }\n"
    "float4 ps( V i ) : SV_Target { return atlas.Sample( clamped, i.uv ) * i.light; }\n";

struct vertex { float pos[4], uv[2], inwards[2]; };
static struct vertex vertices[BLOCKS * BLOCKS * 6];
static UINT32 texels[ATLAS * ATLAS];

static void build_scene(void)
{
    static const int corners[6][2] = { {0, 0}, {1, 0}, {1, 1}, {0, 0}, {1, 1}, {0, 1} };
    const int column = 20, row = 20;
    struct vertex *v = vertices;

    for (int y = 0; y < ATLAS; y++)
        for (int x = 0; x < ATLAS; x++)
            texels[y * ATLAS + x] = y / TILE != row ? 0xff000000 : x / TILE != column ? 0xff00ffff
                                    : 0xff000000 | GREY << 16 | GREY << 8 | GREY;
    /* Seen at an angle, so that the edges cross the pixels everywhere. */
    for (int block = 0; block < BLOCKS * BLOCKS; block++)
        for (int c = 0; c < 6; c++, v++)
        {
            const int *corner = corners[c];
            float x = (block % BLOCKS + corner[0]) * 2.0f / BLOCKS - 1;
            float y = (block / BLOCKS + corner[1]) * 2.0f / BLOCKS - 1;
            float w = 1.6f + 0.35f * x;
            *v = (struct vertex){ { (x * cosf( 0.09f ) - y * sinf( 0.09f )) * 1.2f,
                                    (x * sinf( 0.09f ) + y * cosf( 0.09f )) * 1.2f, 0.5f * w, w },
                                  { (column + corner[0]) * (float)TILE / ATLAS, (row + corner[1]) * (float)TILE / ATLAS },
                                  { 1 - 2 * corner[0], 1 - 2 * corner[1] } };
        }
}

static ID3DBlob *compile( const char *entry, const char *target, const char *qualifier )
{
    D3D_SHADER_MACRO macros[] = { { "ATLAS", qualifier }, { NULL } };
    ID3DBlob *code = NULL, *errors = NULL;
    HRESULT hr = D3DCompile( source, sizeof(source) - 1, "edges", macros, NULL, entry, target, 0, 0, &code, &errors );

    if (errors) printf( "%s\n", (char *)ID3D10Blob_GetBufferPointer( errors ) );
    CHECK( hr );
    return code;
}

int main(void)
{
    static const D3D11_INPUT_ELEMENT_DESC elements[] = {
        { "POSITION", 0, DXGI_FORMAT_R32G32B32A32_FLOAT, 0, 0 },
        { "TEXCOORD", 0, DXGI_FORMAT_R32G32_FLOAT, 0, 16 },
        { "TEXCOORD", 1, DXGI_FORMAT_R32G32_FLOAT, 0, 24 } };
    static const char *qualifiers[] = { "linear", "centroid" };
    D3D11_TEXTURE2D_DESC desc = { ATLAS, ATLAS, 1, 1, DXGI_FORMAT_R8G8B8A8_UNORM, { 1, 0 }, D3D11_USAGE_DEFAULT,
                                  D3D11_BIND_SHADER_RESOURCE };
    D3D11_SUBRESOURCE_DATA image = { texels, ATLAS * 4 }, geometry = { vertices };
    D3D11_BUFFER_DESC buffer_desc = { sizeof(vertices), D3D11_USAGE_DEFAULT, D3D11_BIND_VERTEX_BUFFER };
    D3D11_SAMPLER_DESC sampler_desc = { D3D11_FILTER_MIN_MAG_MIP_POINT, D3D11_TEXTURE_ADDRESS_CLAMP,
                                        D3D11_TEXTURE_ADDRESS_CLAMP, D3D11_TEXTURE_ADDRESS_CLAMP, 0, 1,
                                        D3D11_COMPARISON_NEVER };
    D3D11_RASTERIZER_DESC raster_desc = { D3D11_FILL_SOLID, D3D11_CULL_NONE, .DepthClipEnable = TRUE,
                                          .MultisampleEnable = TRUE };
    D3D11_VIEWPORT viewport = { 0, 0, SIZE, SIZE, 0, 1 };
    /* The tile's own grey around the wall, so that its outline counts as right; alpha tells what was drawn. */
    const float around[4] = { GREY / 255.0f, GREY / 255.0f, GREY / 255.0f, 0 };
    UINT stride = sizeof(struct vertex), offset = 0;
    ID3D11Texture2D *atlas, *target, *resolved, *staging;
    ID3D11ShaderResourceView *view;
    ID3D11RenderTargetView *target_view;
    ID3D11Buffer *buffer;
    ID3D11SamplerState *sampler;
    ID3D11RasterizerState *raster;
    ID3D11Device *device;
    ID3D11DeviceContext *context;
    int wrong[2], drawn;

    setvbuf( stdout, NULL, _IONBF, 0 );
    build_scene();
    CHECK( D3D11CreateDevice( NULL, D3D_DRIVER_TYPE_HARDWARE, NULL, 0, NULL, 0, D3D11_SDK_VERSION, &device, NULL,
                              &context ) );
    CHECK( ID3D11Device_CreateTexture2D( device, &desc, &image, &atlas ) );
    CHECK( ID3D11Device_CreateShaderResourceView( device, (ID3D11Resource *)atlas, NULL, &view ) );
    desc.Width = desc.Height = SIZE;
    desc.BindFlags = D3D11_BIND_RENDER_TARGET;
    CHECK( ID3D11Device_CreateTexture2D( device, &desc, NULL, &resolved ) );
    desc.SampleDesc.Count = 4;
    CHECK( ID3D11Device_CreateTexture2D( device, &desc, NULL, &target ) );
    CHECK( ID3D11Device_CreateRenderTargetView( device, (ID3D11Resource *)target, NULL, &target_view ) );
    desc.SampleDesc.Count = 1;
    desc.BindFlags = 0;
    desc.Usage = D3D11_USAGE_STAGING;
    desc.CPUAccessFlags = D3D11_CPU_ACCESS_READ;
    CHECK( ID3D11Device_CreateTexture2D( device, &desc, NULL, &staging ) );
    CHECK( ID3D11Device_CreateBuffer( device, &buffer_desc, &geometry, &buffer ) );
    CHECK( ID3D11Device_CreateSamplerState( device, &sampler_desc, &sampler ) );
    CHECK( ID3D11Device_CreateRasterizerState( device, &raster_desc, &raster ) );

    for (int i = 0; i < 2; i++)
    {
        ID3DBlob *vs_code = compile( "vs", "vs_4_0", qualifiers[i] ), *ps_code = compile( "ps", "ps_4_0", qualifiers[i] );
        D3D11_MAPPED_SUBRESOURCE map;
        ID3D11VertexShader *vs;
        ID3D11PixelShader *ps;
        ID3D11InputLayout *layout;

        CHECK( ID3D11Device_CreateVertexShader( device, ID3D10Blob_GetBufferPointer( vs_code ),
                                                ID3D10Blob_GetBufferSize( vs_code ), NULL, &vs ) );
        CHECK( ID3D11Device_CreatePixelShader( device, ID3D10Blob_GetBufferPointer( ps_code ),
                                               ID3D10Blob_GetBufferSize( ps_code ), NULL, &ps ) );
        CHECK( ID3D11Device_CreateInputLayout( device, elements, 3, ID3D10Blob_GetBufferPointer( vs_code ),
                                               ID3D10Blob_GetBufferSize( vs_code ), &layout ) );
        ID3D11DeviceContext_ClearRenderTargetView( context, target_view, around );
        ID3D11DeviceContext_OMSetRenderTargets( context, 1, &target_view, NULL );
        ID3D11DeviceContext_RSSetViewports( context, 1, &viewport );
        ID3D11DeviceContext_RSSetState( context, raster );
        ID3D11DeviceContext_IASetInputLayout( context, layout );
        ID3D11DeviceContext_IASetPrimitiveTopology( context, D3D11_PRIMITIVE_TOPOLOGY_TRIANGLELIST );
        ID3D11DeviceContext_IASetVertexBuffers( context, 0, 1, &buffer, &stride, &offset );
        ID3D11DeviceContext_VSSetShader( context, vs, NULL, 0 );
        ID3D11DeviceContext_PSSetShader( context, ps, NULL, 0 );
        ID3D11DeviceContext_PSSetShaderResources( context, 0, 1, &view );
        ID3D11DeviceContext_PSSetSamplers( context, 0, 1, &sampler );
        ID3D11DeviceContext_Draw( context, BLOCKS * BLOCKS * 6, 0 );
        ID3D11DeviceContext_ResolveSubresource( context, (ID3D11Resource *)resolved, 0, (ID3D11Resource *)target, 0,
                                                DXGI_FORMAT_R8G8B8A8_UNORM );
        ID3D11DeviceContext_CopyResource( context, (ID3D11Resource *)staging, (ID3D11Resource *)resolved );
        CHECK( ID3D11DeviceContext_Map( context, (ID3D11Resource *)staging, 0, D3D11_MAP_READ, 0, &map ) );
        wrong[i] = drawn = 0;
        for (int y = 0; y < SIZE; y++)
            for (int x = 0; x < SIZE; x++)
            {
                const BYTE *pixel = (BYTE *)map.pData + y * map.RowPitch + x * 4;
                /* A resolve may round. */
                if (abs( pixel[0] - GREY ) > 1 || abs( pixel[2] - GREY ) > 1) wrong[i]++;
                drawn += pixel[3] == 255;
            }
        ID3D11DeviceContext_Unmap( context, (ID3D11Resource *)staging, 0 );
        printf( "%s: %d of %d pixels from a neighbouring tile\n", qualifiers[i], wrong[i], drawn );
        if (drawn < SIZE * SIZE / 4) return 2;
    }
    return !wrong[0] ? 2 : wrong[1] ? 1 : 0;
}
