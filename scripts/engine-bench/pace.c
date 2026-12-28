/* pace.c — a Direct3D 12 game's frame loop, to see what holds its frame rate.
 *
 * pace.exe SYNC WAITABLE PHASE...      with PHASE = SIM:CPU:GPU:SECONDS
 *
 * Two threads, as in Minecraft: one simulates a frame (SIM ms) while the other
 * waits for the swap chain's frame latency handle, records the frame simulated
 * before it (CPU ms) and gives it to the GPU (GPU ms of buffer copies). Each
 * phase prints one line: the frame rate, the median and worst frame, and the
 * age of the input a picture shows when the GPU is done with it.
 *
 * Each frame carries its number, modulo 256, in its red channel. With
 * PACE_TRACE naming a file, every frame's phase, number and input time goes
 * there on the system's clock, for shown.c and lag.py.
 */
#define COBJMACROS
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <d3d12.h>
#include <dxgi1_6.h>
#include <stdio.h>
#include <stdlib.h>

#define CHECK( call ) do { HRESULT hr_ = (call); if (FAILED(hr_)) { \
        printf( "%s = %#lx\n", #call, (unsigned long)hr_ ); ExitProcess( 1 ); } } while (0)
#define BUFFERS 3
#define INFLIGHT 3
#define COPY_BYTES ((UINT64)4 << 20)
#define MAX_FRAMES 65536

struct phase { double sim, cpu, gpu, seconds; };

static struct phase phases[8];
static int phase_count;
static volatile LONG phase_index;
static HANDLE simulated, taken, fence_event;
static double input_time;           /* of the frame handed over */
static double inputs[MAX_FRAMES], done[MAX_FRAMES];
static int phase_of[MAX_FRAMES];
static volatile LONG frames;
static ID3D12Fence *fence, *copy_fence;
static LARGE_INTEGER frequency;

static double now_ms(void)
{
    LARGE_INTEGER t;
    QueryPerformanceCounter( &t );
    return t.QuadPart * 1000.0 / frequency.QuadPart;
}

static void work( double ms )
{
    double end = now_ms() + ms;
    while (now_ms() < end) YieldProcessor();
}

static DWORD WINAPI simulate( void *arg )
{
    for (;;)
    {
        double input = now_ms();
        work( phases[phase_index].sim );
        WaitForSingleObject( taken, INFINITE );
        input_time = input;
        ReleaseSemaphore( simulated, 1, NULL );
    }
    return 0;
}

static DWORD WINAPI watch_gpu( void *arg )
{
    for (UINT64 n = 1; n < MAX_FRAMES; n++)
    {
        if (ID3D12Fence_GetCompletedValue( fence ) < n)
        {
            ID3D12Fence_SetEventOnCompletion( fence, n, fence_event );
            WaitForSingleObject( fence_event, INFINITE );
        }
        done[n] = now_ms();
    }
    return 0;
}

static int compare( const void *a, const void *b )
{
    double x = *(const double *)a, y = *(const double *)b;
    return (x > y) - (x < y);
}

/* What to add to now_ms() for milliseconds since 1970. */
static double unix_offset(void)
{
    double best = 1e9, offset = 0;

    for (int i = 0; i < 1000; i++)
    {
        FILETIME time;
        double before = now_ms(), after;
        GetSystemTimePreciseAsFileTime( &time );
        after = now_ms();
        if (after - before >= best) continue;
        best = after - before;
        offset = (((UINT64)time.dwHighDateTime << 32 | time.dwLowDateTime) - 116444736000000000ull) / 1e4
                 - (before + after) / 2;
    }
    return offset;
}

static void trace( int last )
{
    double offset = unix_offset();
    FILE *file = getenv( "PACE_TRACE" ) ? fopen( getenv( "PACE_TRACE" ), "w" ) : NULL;

    if (!file) return;
    for (int n = 1; n < last; n++)
        fprintf( file, "%d %d %.3f %.3f\n", phase_of[n], n, inputs[n] + offset, done[n] ? done[n] + offset : 0 );
    fclose( file );
}

static void report( int last )
{
    static double times[MAX_FRAMES];

    for (int p = 0; p < phase_count; p++)
    {
        double age = 0, start = 0, end = 0;
        int count = 0;

        for (int n = 1; n < last; n++)
        {
            if (phase_of[n] != p || phase_of[n - 1] != p || !done[n]) continue;
            /* Leave the first second to settle. */
            if (!start) start = done[n];
            if (done[n] < start + 1000) continue;
            times[count++] = done[n] - done[n - 1];
            age += done[n] - inputs[n];
            end += done[n] - done[n - 1];
        }
        if (!count) continue;
        qsort( times, count, sizeof(*times), compare );
        printf( "phase %d sim %.1f cpu %.1f gpu %.1f: %.1f FPS, frame %.2f ms (99%%: %.2f), input %.1f ms old\n",
                p, phases[p].sim, phases[p].cpu, phases[p].gpu, count * 1000.0 / end, times[count / 2],
                times[count * 99 / 100], age / count );
    }
}

static ID3D12Resource *buffer( ID3D12Device *device, D3D12_HEAP_TYPE type, UINT64 size, D3D12_RESOURCE_STATES state )
{
    D3D12_HEAP_PROPERTIES heap = { type };
    D3D12_RESOURCE_DESC desc = { D3D12_RESOURCE_DIMENSION_BUFFER, 0, size, 1, 1, 1, DXGI_FORMAT_UNKNOWN,
                                 { 1, 0 }, D3D12_TEXTURE_LAYOUT_ROW_MAJOR };
    ID3D12Resource *ret;

    CHECK( ID3D12Device_CreateCommittedResource( device, &heap, D3D12_HEAP_FLAG_NONE, &desc, state, NULL,
                                                 &IID_ID3D12Resource, (void **)&ret ) );
    return ret;
}

int main( int argc, char **argv )
{
    int sync = argc > 1 ? atoi( argv[1] ) : 0, waitable = argc > 2 ? atoi( argv[2] ) : 1;
    D3D12_COMMAND_QUEUE_DESC queue_desc = { D3D12_COMMAND_LIST_TYPE_DIRECT };
    DXGI_SWAP_CHAIN_DESC1 desc = { 0 };
    WNDCLASSW class = { 0 };
    ID3D12Device *device;
    ID3D12CommandQueue *queue;
    ID3D12CommandAllocator *allocators[INFLIGHT];
    ID3D12GraphicsCommandList *list;
    ID3D12DescriptorHeap *heap;
    ID3D12Resource *source, *target, *back[BUFFERS];
    ID3D12CommandList *lists[1];
    D3D12_CPU_DESCRIPTOR_HANDLE rtv;
    D3D12_DESCRIPTOR_HEAP_DESC heap_desc = { D3D12_DESCRIPTOR_HEAP_TYPE_RTV, BUFFERS };
    IDXGIFactory5 *factory;
    IDXGISwapChain1 *chain1;
    IDXGISwapChain3 *chain;
    HANDLE latency = NULL, slot_event;
    BOOL tearing = FALSE;
    double per_copy = 0, phase_end;
    UINT increment;
    HWND window;

    setvbuf( stdout, NULL, _IONBF, 0 );
    QueryPerformanceFrequency( &frequency );
    for (int i = 3; i < argc && phase_count < 8; i++)
        if (sscanf( argv[i], "%lf:%lf:%lf:%lf", &phases[phase_count].sim, &phases[phase_count].cpu,
                    &phases[phase_count].gpu, &phases[phase_count].seconds ) == 4) phase_count++;
    if (!phase_count) return 2;

    class.lpfnWndProc = DefWindowProcW;
    class.hInstance = GetModuleHandleW( NULL );
    class.lpszClassName = L"Pace";
    RegisterClassW( &class );
    window = CreateWindowW( L"Pace", L"pace", WS_OVERLAPPEDWINDOW | WS_VISIBLE, 0, 0, 640, 480, NULL, NULL,
                            class.hInstance, NULL );

    CHECK( D3D12CreateDevice( NULL, D3D_FEATURE_LEVEL_11_0, &IID_ID3D12Device, (void **)&device ) );
    CHECK( ID3D12Device_CreateCommandQueue( device, &queue_desc, &IID_ID3D12CommandQueue, (void **)&queue ) );
    CHECK( CreateDXGIFactory2( 0, &IID_IDXGIFactory5, (void **)&factory ) );
    IDXGIFactory5_CheckFeatureSupport( factory, DXGI_FEATURE_PRESENT_ALLOW_TEARING, &tearing, sizeof(tearing) );
    desc.Width = 640;
    desc.Height = 480;
    desc.Format = DXGI_FORMAT_R8G8B8A8_UNORM;
    desc.SampleDesc.Count = 1;
    desc.BufferUsage = DXGI_USAGE_RENDER_TARGET_OUTPUT;
    desc.BufferCount = BUFFERS;
    desc.SwapEffect = DXGI_SWAP_EFFECT_FLIP_DISCARD;
    if (waitable) desc.Flags |= DXGI_SWAP_CHAIN_FLAG_FRAME_LATENCY_WAITABLE_OBJECT;
    if (tearing && !sync) desc.Flags |= DXGI_SWAP_CHAIN_FLAG_ALLOW_TEARING;
    CHECK( IDXGIFactory5_CreateSwapChainForHwnd( factory, (IUnknown *)queue, window, &desc, NULL, NULL, &chain1 ) );
    CHECK( IDXGISwapChain1_QueryInterface( chain1, &IID_IDXGISwapChain3, (void **)&chain ) );
    if (waitable)
    {
        CHECK( IDXGISwapChain3_SetMaximumFrameLatency( chain, 1 ) );
        latency = IDXGISwapChain3_GetFrameLatencyWaitableObject( chain );
    }

    CHECK( ID3D12Device_CreateDescriptorHeap( device, &heap_desc, &IID_ID3D12DescriptorHeap, (void **)&heap ) );
    increment = ID3D12Device_GetDescriptorHandleIncrementSize( device, D3D12_DESCRIPTOR_HEAP_TYPE_RTV );
    heap->lpVtbl->GetCPUDescriptorHandleForHeapStart( heap, &rtv );
    for (int i = 0; i < BUFFERS; i++)
    {
        D3D12_CPU_DESCRIPTOR_HANDLE view = { rtv.ptr + (SIZE_T)i * increment };
        CHECK( IDXGISwapChain3_GetBuffer( chain, i, &IID_ID3D12Resource, (void **)&back[i] ) );
        ID3D12Device_CreateRenderTargetView( device, back[i], NULL, view );
    }
    for (int i = 0; i < INFLIGHT; i++)
        CHECK( ID3D12Device_CreateCommandAllocator( device, D3D12_COMMAND_LIST_TYPE_DIRECT,
                                                    &IID_ID3D12CommandAllocator, (void **)&allocators[i] ) );
    CHECK( ID3D12Device_CreateCommandList( device, 0, D3D12_COMMAND_LIST_TYPE_DIRECT, allocators[0], NULL,
                                           &IID_ID3D12GraphicsCommandList, (void **)&list ) );
    ID3D12GraphicsCommandList_Close( list );
    CHECK( ID3D12Device_CreateFence( device, 0, D3D12_FENCE_FLAG_NONE, &IID_ID3D12Fence, (void **)&fence ) );
    CHECK( ID3D12Device_CreateFence( device, 0, D3D12_FENCE_FLAG_NONE, &IID_ID3D12Fence, (void **)&copy_fence ) );
    fence_event = CreateEventW( NULL, FALSE, FALSE, NULL );
    slot_event = CreateEventW( NULL, FALSE, FALSE, NULL );
    source = buffer( device, D3D12_HEAP_TYPE_DEFAULT, COPY_BYTES, D3D12_RESOURCE_STATE_COMMON );
    target = buffer( device, D3D12_HEAP_TYPE_DEFAULT, COPY_BYTES, D3D12_RESOURCE_STATE_COMMON );
    lists[0] = (ID3D12CommandList *)list;

    /* How long one copy takes, the last of four tries. */
    for (int pass = 0; pass < 4; pass++)
    {
        double start;
        ID3D12CommandAllocator_Reset( allocators[0] );
        ID3D12GraphicsCommandList_Reset( list, allocators[0], NULL );
        for (int i = 0; i < 64; i++)
            ID3D12GraphicsCommandList_CopyBufferRegion( list, target, 0, source, 0, COPY_BYTES );
        ID3D12GraphicsCommandList_Close( list );
        start = now_ms();
        ID3D12CommandQueue_ExecuteCommandLists( queue, 1, lists );
        ID3D12CommandQueue_Signal( queue, copy_fence, pass + 1 );
        ID3D12Fence_SetEventOnCompletion( copy_fence, pass + 1, slot_event );
        WaitForSingleObject( slot_event, INFINITE );
        per_copy = (now_ms() - start) / 64;
    }
    /* The same work again for a run that is compared with another. */
    if (getenv( "PACE_COPY_MS" )) per_copy = atof( getenv( "PACE_COPY_MS" ) );
    printf( "sync %d waitable %d tearing %d, %.3f ms per copy\n", sync, waitable, tearing, per_copy );

    simulated = CreateSemaphoreW( NULL, 0, 1, NULL );
    taken = CreateSemaphoreW( NULL, 1, 1, NULL );
    CreateThread( NULL, 0, simulate, NULL, 0, NULL );
    CreateThread( NULL, 0, watch_gpu, NULL, 0, NULL );

    phase_end = now_ms() + phases[0].seconds * 1000;
    for (UINT64 n = 1; n < MAX_FRAMES; n++)
    {
        D3D12_RESOURCE_BARRIER barrier = { D3D12_RESOURCE_BARRIER_TYPE_TRANSITION };
        float colour[4] = { (n & 255) / 255.0f, 0.5f, 0.3f, 1.0f };
        D3D12_CPU_DESCRIPTOR_HANDLE view;
        int slot = n % INFLIGHT, copies;
        UINT index;
        MSG msg;

        if (now_ms() > phase_end)
        {
            if (phase_index + 1 == phase_count) { report( (int)n ); trace( (int)n ); ExitProcess( 0 ); }
            phase_end = now_ms() + phases[phase_index + 1].seconds * 1000;
            InterlockedIncrement( &phase_index );
        }
        while (PeekMessageW( &msg, NULL, 0, 0, PM_REMOVE )) DispatchMessageW( &msg );
        if (latency) WaitForSingleObject( latency, 1000 );
        WaitForSingleObject( simulated, INFINITE );
        inputs[n] = input_time;
        phase_of[n] = phase_index;
        ReleaseSemaphore( taken, 1, NULL );

        work( phases[phase_index].cpu );
        if (n > INFLIGHT && ID3D12Fence_GetCompletedValue( fence ) < n - INFLIGHT)
        {
            ID3D12Fence_SetEventOnCompletion( fence, n - INFLIGHT, slot_event );
            WaitForSingleObject( slot_event, INFINITE );
        }
        ID3D12CommandAllocator_Reset( allocators[slot] );
        ID3D12GraphicsCommandList_Reset( list, allocators[slot], NULL );
        copies = (int)(phases[phase_index].gpu / per_copy + 0.5);
        for (int i = 0; i < copies; i++)
            ID3D12GraphicsCommandList_CopyBufferRegion( list, target, 0, source, 0, COPY_BYTES );
        index = IDXGISwapChain3_GetCurrentBackBufferIndex( chain );
        view.ptr = rtv.ptr + (SIZE_T)index * increment;
        barrier.Transition.pResource = back[index];
        barrier.Transition.Subresource = D3D12_RESOURCE_BARRIER_ALL_SUBRESOURCES;
        barrier.Transition.StateBefore = D3D12_RESOURCE_STATE_PRESENT;
        barrier.Transition.StateAfter = D3D12_RESOURCE_STATE_RENDER_TARGET;
        ID3D12GraphicsCommandList_ResourceBarrier( list, 1, &barrier );
        ID3D12GraphicsCommandList_ClearRenderTargetView( list, view, colour, 0, NULL );
        barrier.Transition.StateBefore = D3D12_RESOURCE_STATE_RENDER_TARGET;
        barrier.Transition.StateAfter = D3D12_RESOURCE_STATE_PRESENT;
        ID3D12GraphicsCommandList_ResourceBarrier( list, 1, &barrier );
        ID3D12GraphicsCommandList_Close( list );
        ID3D12CommandQueue_ExecuteCommandLists( queue, 1, lists );
        ID3D12CommandQueue_Signal( queue, fence, n );
        IDXGISwapChain3_Present( chain, sync, tearing && !sync ? DXGI_PRESENT_ALLOW_TEARING : 0 );
    }
    return 0;
}
