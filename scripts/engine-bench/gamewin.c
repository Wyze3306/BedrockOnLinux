/* gamewin — a window that goes fullscreen and back the way Minecraft does.
 *
 * Window class "Bedrock", one render thread presenting with Vulkan, one
 * thread for the messages. Windowed, the style is WS_OVERLAPPEDWINDOW;
 * fullscreen, the game drops the caption's border and the sizing frame and
 * leaves the window maximized over the whole monitor (style 0x154b0000). The
 * picture has a square of its own colour in each corner, so a screenshot
 * tells where it really is.
 *
 * Commands on standard input, one a line: fs, win, state, quit. Each answers
 * with a line "state ..." once the window is what was asked.
 *
 * GAMEWIN_START=windowed|maximized|fullscreen. "fullscreen" is what the game
 * does when its settings say Fullscreen: maximized first, a swap chain at
 * that size, then fullscreen.
 *
 * GAMEWIN_BUSY=MS: after the window went fullscreen, its thread only looks at
 * its messages every so many milliseconds, five times, as a game that loads.
 *
 * Build: x86_64-w64-mingw32-gcc -O2 -I <vulkan headers> gamewin.c -o gamewin.exe -lgdi32
 */
#define WIN32_LEAN_AND_MEAN
#define VK_NO_PROTOTYPES
#define VK_USE_PLATFORM_WIN32_KHR
#include <windows.h>
#include <vulkan/vulkan.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define WM_COMMAND_LINE (WM_APP + 1)
#define CORNER 48
#define CK(x) do { VkResult r_ = (x); if (r_ < 0) { fprintf(stderr, "%s = %d\n", #x, r_); fflush(stderr); ExitProcess(3); } } while (0)

#define FUNCS(X) \
    X(vkCreateDevice) X(vkEnumeratePhysicalDevices) X(vkGetPhysicalDeviceProperties) \
    X(vkGetPhysicalDeviceQueueFamilyProperties) X(vkGetPhysicalDeviceMemoryProperties) \
    X(vkCreateWin32SurfaceKHR) X(vkGetPhysicalDeviceSurfaceSupportKHR) \
    X(vkGetPhysicalDeviceSurfaceCapabilitiesKHR) X(vkGetDeviceQueue) X(vkCreateSwapchainKHR) \
    X(vkDestroySwapchainKHR) X(vkGetSwapchainImagesKHR) X(vkAcquireNextImageKHR) X(vkQueuePresentKHR) \
    X(vkQueueSubmit) X(vkQueueWaitIdle) X(vkCreateCommandPool) X(vkAllocateCommandBuffers) \
    X(vkBeginCommandBuffer) X(vkEndCommandBuffer) X(vkCmdPipelineBarrier) X(vkCmdCopyBufferToImage) \
    X(vkCreateSemaphore) X(vkCreateBuffer) X(vkDestroyBuffer) X(vkGetBufferMemoryRequirements) \
    X(vkAllocateMemory) X(vkFreeMemory) X(vkBindBufferMemory) X(vkMapMemory)
#define X(name) static PFN_##name name;
FUNCS(X)
#undef X

static HWND window;
static volatile LONG frames, swap_width, swap_height, closing;
static HANDLE first_swapchain;
static BOOL fullscreen;
static WINDOWPLACEMENT placement = { sizeof(placement) };
static LONG windowed_style;
static DWORD busy;

static VkInstance instance;
static VkPhysicalDevice gpu;
static VkDevice device;
static VkQueue queue;
static VkSurfaceKHR surface;
static VkSwapchainKHR swapchain;
static VkImage images[16];
static VkBuffer buffer;
static VkDeviceMemory memory;
static unsigned int *pixels;
static VkExtent2D extent;

static void fill( int x, int y, int w, int h, unsigned int colour )
{
    int i, j;

    for (j = max( y, 0 ); j < y + h && j < (int)extent.height; j++)
        for (i = max( x, 0 ); i < x + w && i < (int)extent.width; i++)
            pixels[j * extent.width + i] = colour;
}

static void draw( unsigned int frame )
{
    int w = extent.width, h = extent.height;

    fill( w / 2 - 100, h / 2 - 20, 200, 40, 0xff207040 );
    fill( w / 2 - 100 + frame * 8 % 180, h / 2 - 20, 20, 40, 0xffffffff );
}

static void create_swapchain(void)
{
    VkSurfaceCapabilitiesKHR caps;
    VkSwapchainCreateInfoKHR info = { VK_STRUCTURE_TYPE_SWAPCHAIN_CREATE_INFO_KHR };
    VkBufferCreateInfo buffer_info = { VK_STRUCTURE_TYPE_BUFFER_CREATE_INFO };
    VkMemoryAllocateInfo alloc = { VK_STRUCTURE_TYPE_MEMORY_ALLOCATE_INFO };
    VkPhysicalDeviceMemoryProperties props;
    VkMemoryRequirements reqs;
    uint32_t i, count = 16;

    for (;;)
    {
        CK( vkGetPhysicalDeviceSurfaceCapabilitiesKHR( gpu, surface, &caps ) );
        if (caps.currentExtent.width && caps.currentExtent.height) break;
        if (closing) return;
        Sleep( 20 );
    }
    vkQueueWaitIdle( queue );
    extent = caps.currentExtent;
    info.surface = surface;
    info.minImageCount = max( 3, caps.minImageCount );
    info.imageFormat = VK_FORMAT_B8G8R8A8_UNORM;
    info.imageColorSpace = VK_COLOR_SPACE_SRGB_NONLINEAR_KHR;
    info.imageExtent = extent;
    info.imageArrayLayers = 1;
    info.imageUsage = VK_IMAGE_USAGE_TRANSFER_DST_BIT;
    info.preTransform = caps.currentTransform;
    info.compositeAlpha = VK_COMPOSITE_ALPHA_OPAQUE_BIT_KHR;
    info.presentMode = VK_PRESENT_MODE_FIFO_KHR;
    info.clipped = VK_TRUE;
    info.oldSwapchain = swapchain;
    CK( vkCreateSwapchainKHR( device, &info, NULL, &swapchain ) );
    if (info.oldSwapchain) vkDestroySwapchainKHR( device, info.oldSwapchain, NULL );
    CK( vkGetSwapchainImagesKHR( device, swapchain, &count, images ) );

    if (buffer) vkDestroyBuffer( device, buffer, NULL );
    if (memory) vkFreeMemory( device, memory, NULL );
    buffer_info.size = (VkDeviceSize)extent.width * extent.height * 4;
    buffer_info.usage = VK_BUFFER_USAGE_TRANSFER_SRC_BIT;
    CK( vkCreateBuffer( device, &buffer_info, NULL, &buffer ) );
    vkGetBufferMemoryRequirements( device, buffer, &reqs );
    vkGetPhysicalDeviceMemoryProperties( gpu, &props );
    for (i = 0; i < props.memoryTypeCount; i++)
        if ((reqs.memoryTypeBits & (1u << i)) && (props.memoryTypes[i].propertyFlags & 6) == 6) break;
    alloc.allocationSize = reqs.size;
    alloc.memoryTypeIndex = i;
    CK( vkAllocateMemory( device, &alloc, NULL, &memory ) );
    CK( vkBindBufferMemory( device, buffer, memory, 0 ) );
    CK( vkMapMemory( device, memory, 0, VK_WHOLE_SIZE, 0, (void **)&pixels ) );
    fill( 0, 0, extent.width, extent.height, 0xff207040 );
    fill( 0, 0, CORNER, CORNER, 0xffff0000 );
    fill( extent.width - CORNER, 0, CORNER, CORNER, 0xff00ff00 );
    fill( 0, extent.height - CORNER, CORNER, CORNER, 0xff0000ff );
    fill( extent.width - CORNER, extent.height - CORNER, CORNER, CORNER, 0xffffff00 );
    swap_width = extent.width;
    swap_height = extent.height;
    printf( "swapchain %ux%u\n", extent.width, extent.height );
    fflush( stdout );
    SetEvent( first_swapchain );
}

static void barrier( VkCommandBuffer cmd, VkImage image, VkImageLayout from, VkImageLayout to )
{
    VkImageMemoryBarrier b = { VK_STRUCTURE_TYPE_IMAGE_MEMORY_BARRIER };

    b.srcAccessMask = b.dstAccessMask = VK_ACCESS_MEMORY_READ_BIT | VK_ACCESS_MEMORY_WRITE_BIT;
    b.oldLayout = from;
    b.newLayout = to;
    b.srcQueueFamilyIndex = b.dstQueueFamilyIndex = VK_QUEUE_FAMILY_IGNORED;
    b.image = image;
    b.subresourceRange.aspectMask = VK_IMAGE_ASPECT_COLOR_BIT;
    b.subresourceRange.levelCount = b.subresourceRange.layerCount = 1;
    vkCmdPipelineBarrier( cmd, VK_PIPELINE_STAGE_ALL_COMMANDS_BIT, VK_PIPELINE_STAGE_ALL_COMMANDS_BIT,
                          0, 0, NULL, 0, NULL, 1, &b );
}

static DWORD WINAPI render( void *arg )
{
    static const char *const instance_exts[] = { "VK_KHR_surface", "VK_KHR_win32_surface" };
    static const char *const device_exts[] = { "VK_KHR_swapchain" };
    static const float priority = 1.0f;
    PFN_vkGetInstanceProcAddr vkGetInstanceProcAddr;
    PFN_vkCreateInstance vkCreateInstance;
    VkApplicationInfo app = { VK_STRUCTURE_TYPE_APPLICATION_INFO };
    VkInstanceCreateInfo instance_info = { VK_STRUCTURE_TYPE_INSTANCE_CREATE_INFO };
    VkWin32SurfaceCreateInfoKHR surface_info = { VK_STRUCTURE_TYPE_WIN32_SURFACE_CREATE_INFO_KHR };
    VkDeviceQueueCreateInfo queue_info = { VK_STRUCTURE_TYPE_DEVICE_QUEUE_CREATE_INFO };
    VkDeviceCreateInfo device_info = { VK_STRUCTURE_TYPE_DEVICE_CREATE_INFO };
    VkCommandPoolCreateInfo pool_info = { VK_STRUCTURE_TYPE_COMMAND_POOL_CREATE_INFO };
    VkCommandBufferAllocateInfo cmd_info = { VK_STRUCTURE_TYPE_COMMAND_BUFFER_ALLOCATE_INFO };
    VkSemaphoreCreateInfo sem_info = { VK_STRUCTURE_TYPE_SEMAPHORE_CREATE_INFO };
    VkCommandBufferBeginInfo begin = { VK_STRUCTURE_TYPE_COMMAND_BUFFER_BEGIN_INFO };
    VkPipelineStageFlags stage = VK_PIPELINE_STAGE_ALL_COMMANDS_BIT;
    VkPhysicalDeviceProperties props;
    VkSemaphore acquired, rendered;
    VkCommandBuffer cmd;
    VkCommandPool pool;
    HMODULE vulkan;
    uint32_t count = 1;
    VkResult result;
    BOOL stale;

    if (!(vulkan = LoadLibraryA( "vulkan-1.dll" ))) { fputs( "no vulkan-1.dll\n", stderr ); ExitProcess( 3 ); }
    vkGetInstanceProcAddr = (void *)GetProcAddress( vulkan, "vkGetInstanceProcAddr" );
    vkCreateInstance = (void *)vkGetInstanceProcAddr( NULL, "vkCreateInstance" );
    app.apiVersion = VK_API_VERSION_1_1;
    instance_info.pApplicationInfo = &app;
    instance_info.enabledExtensionCount = 2;
    instance_info.ppEnabledExtensionNames = instance_exts;
    CK( vkCreateInstance( &instance_info, NULL, &instance ) );
#define X(name) name = (void *)vkGetInstanceProcAddr( instance, #name );
FUNCS(X)
#undef X
    CK( vkEnumeratePhysicalDevices( instance, &count, &gpu ) );
    vkGetPhysicalDeviceProperties( gpu, &props );
    printf( "gpu %s\n", props.deviceName );
    surface_info.hinstance = GetModuleHandleW( NULL );
    surface_info.hwnd = window;
    CK( vkCreateWin32SurfaceKHR( instance, &surface_info, NULL, &surface ) );
    queue_info.queueCount = 1;
    queue_info.pQueuePriorities = &priority;
    device_info.queueCreateInfoCount = 1;
    device_info.pQueueCreateInfos = &queue_info;
    device_info.enabledExtensionCount = 1;
    device_info.ppEnabledExtensionNames = device_exts;
    CK( vkCreateDevice( gpu, &device_info, NULL, &device ) );
    vkGetDeviceQueue( device, 0, 0, &queue );
    pool_info.flags = VK_COMMAND_POOL_CREATE_RESET_COMMAND_BUFFER_BIT;
    CK( vkCreateCommandPool( device, &pool_info, NULL, &pool ) );
    cmd_info.commandPool = pool;
    cmd_info.commandBufferCount = 1;
    CK( vkAllocateCommandBuffers( device, &cmd_info, &cmd ) );
    CK( vkCreateSemaphore( device, &sem_info, NULL, &acquired ) );
    CK( vkCreateSemaphore( device, &sem_info, NULL, &rendered ) );
    create_swapchain();

    while (!closing)
    {
        VkBufferImageCopy copy = { 0 };
        VkSubmitInfo submit = { VK_STRUCTURE_TYPE_SUBMIT_INFO };
        VkPresentInfoKHR present = { VK_STRUCTURE_TYPE_PRESENT_INFO_KHR };
        uint32_t index;

        result = vkAcquireNextImageKHR( device, swapchain, ~0ull, acquired, VK_NULL_HANDLE, &index );
        if (result == VK_ERROR_OUT_OF_DATE_KHR) { create_swapchain(); continue; }
        CK( result );
        stale = result == VK_SUBOPTIMAL_KHR;
        draw( frames );
        begin.flags = VK_COMMAND_BUFFER_USAGE_ONE_TIME_SUBMIT_BIT;
        CK( vkBeginCommandBuffer( cmd, &begin ) );
        barrier( cmd, images[index], VK_IMAGE_LAYOUT_UNDEFINED, VK_IMAGE_LAYOUT_TRANSFER_DST_OPTIMAL );
        copy.imageSubresource.aspectMask = VK_IMAGE_ASPECT_COLOR_BIT;
        copy.imageSubresource.layerCount = 1;
        copy.imageExtent.width = extent.width;
        copy.imageExtent.height = extent.height;
        copy.imageExtent.depth = 1;
        vkCmdCopyBufferToImage( cmd, buffer, images[index], VK_IMAGE_LAYOUT_TRANSFER_DST_OPTIMAL, 1, &copy );
        barrier( cmd, images[index], VK_IMAGE_LAYOUT_TRANSFER_DST_OPTIMAL, VK_IMAGE_LAYOUT_PRESENT_SRC_KHR );
        CK( vkEndCommandBuffer( cmd ) );
        submit.waitSemaphoreCount = submit.signalSemaphoreCount = submit.commandBufferCount = 1;
        submit.pWaitSemaphores = &acquired;
        submit.pWaitDstStageMask = &stage;
        submit.pCommandBuffers = &cmd;
        submit.pSignalSemaphores = &rendered;
        CK( vkQueueSubmit( queue, 1, &submit, VK_NULL_HANDLE ) );
        present.waitSemaphoreCount = present.swapchainCount = 1;
        present.pWaitSemaphores = &rendered;
        present.pSwapchains = &swapchain;
        present.pImageIndices = &index;
        result = vkQueuePresentKHR( queue, &present );
        vkQueueWaitIdle( queue );
        InterlockedIncrement( &frames );
        if (result == VK_ERROR_OUT_OF_DATE_KHR || result == VK_SUBOPTIMAL_KHR) stale = TRUE;
        else CK( result );
        if (stale) create_swapchain();
        Sleep( 10 );
    }
    return 0;
}

static void enter_fullscreen(void)
{
    MONITORINFO monitor = { sizeof(monitor) };
    RECT rect;
    LONG style = GetWindowLongW( window, GWL_STYLE );

    windowed_style = style;
    GetWindowPlacement( window, &placement );
    GetMonitorInfoW( MonitorFromWindow( window, MONITOR_DEFAULTTONEAREST ), &monitor );
    fullscreen = TRUE;
    style &= ~(WS_BORDER | WS_THICKFRAME);
    SetWindowLongW( window, GWL_STYLE, style );
    if (!(style & WS_MAXIMIZE)) ShowWindow( window, SW_MAXIMIZE );
    rect = monitor.rcMonitor;
    AdjustWindowRectEx( &rect, style, FALSE, GetWindowLongW( window, GWL_EXSTYLE ) );
    SetWindowPos( window, 0, rect.left, rect.top, rect.right - rect.left, rect.bottom - rect.top,
                  SWP_NOZORDER | SWP_FRAMECHANGED );
    /* A game that loads gets around to its messages now and then. */
    for (int i = 0; busy && i < 5; i++)
    {
        MSG msg;

        while (PeekMessageW( &msg, NULL, 0, 0, PM_REMOVE )) DispatchMessageW( &msg );
        Sleep( busy );
    }
}

static void leave_fullscreen(void)
{
    fullscreen = FALSE;
    SetWindowLongW( window, GWL_STYLE, windowed_style );
    SetWindowPlacement( window, &placement );
    SetWindowPos( window, 0, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_NOZORDER | SWP_FRAMECHANGED );
}

static void print_state(void)
{
    RECT rect, client;
    POINT origin = { 0, 0 };

    GetWindowRect( window, &rect );
    GetClientRect( window, &client );
    ClientToScreen( window, &origin );
    printf( "state %s style %08lx window %ld,%ld %ldx%ld client %ld,%ld %ldx%ld swapchain %ldx%ld frames %ld "
            "zoomed %d iconic %d foreground %d screen %dx%d\n", fullscreen ? "fullscreen" : "windowed",
            GetWindowLongW( window, GWL_STYLE ), rect.left, rect.top, rect.right - rect.left,
            rect.bottom - rect.top, origin.x, origin.y, client.right, client.bottom, swap_width, swap_height,
            frames, IsZoomed( window ), IsIconic( window ), GetForegroundWindow() == window,
            GetSystemMetrics( SM_CXSCREEN ), GetSystemMetrics( SM_CYSCREEN ) );
    fflush( stdout );
}

static LRESULT CALLBACK proc( HWND hwnd, UINT msg, WPARAM wparam, LPARAM lparam )
{
    switch (msg)
    {
    case WM_COMMAND_LINE:
        if (wparam == 'f' && !fullscreen) enter_fullscreen();
        else if (wparam == 'w' && fullscreen) leave_fullscreen();
        else if (wparam == 'q') DestroyWindow( hwnd );
        if (wparam != 'q') print_state();
        return 0;
    case WM_KEYDOWN:
        if (wparam != VK_F11) break;
        puts( "F11" );
        if (fullscreen) leave_fullscreen();
        else enter_fullscreen();
        print_state();
        return 0;
    case WM_SIZE:
        printf( "WM_SIZE %u %dx%d\n", (unsigned int)wparam, LOWORD(lparam), HIWORD(lparam) );
        fflush( stdout );
        break;
    case WM_DESTROY:
        closing = 1;
        PostQuitMessage( 0 );
        return 0;
    }
    return DefWindowProcW( hwnd, msg, wparam, lparam );
}

static DWORD WINAPI commands( void *arg )
{
    char line[64];

    while (fgets( line, sizeof(line), stdin )) PostMessageW( window, WM_COMMAND_LINE, line[0], 0 );
    PostMessageW( window, WM_COMMAND_LINE, 'q', 0 );
    return 0;
}

int main(void)
{
    const char *start = getenv( "GAMEWIN_START" ), *wait = getenv( "GAMEWIN_BUSY" );
    WNDCLASSW class = { 0 };
    MSG msg;

    if (!start) start = "windowed";
    if (wait) busy = atoi( wait );
    SetProcessDPIAware();
    class.style = CS_HREDRAW | CS_VREDRAW;
    class.lpfnWndProc = proc;
    class.hInstance = GetModuleHandleW( NULL );
    class.hCursor = LoadCursorW( NULL, (const WCHAR *)IDC_ARROW );
    class.hbrBackground = GetStockObject( BLACK_BRUSH );
    class.lpszClassName = L"Bedrock";
    RegisterClassW( &class );
    first_swapchain = CreateEventW( NULL, TRUE, FALSE, NULL );
    window = CreateWindowExW( 0, L"Bedrock", L"Minecraft", WS_OVERLAPPEDWINDOW, 200, 100, 1000, 640, 0, 0,
                              class.hInstance, NULL );
    ShowWindow( window, strcmp( start, "windowed" ) ? SW_SHOWMAXIMIZED : SW_SHOWDEFAULT );
    CreateThread( NULL, 0, render, NULL, 0, NULL );
    CreateThread( NULL, 0, commands, NULL, 0, NULL );
    if (!strcmp( start, "fullscreen" ))
    {
        /* the game makes its swap chain first, on its render thread */
        WaitForSingleObject( first_swapchain, 10000 );
        enter_fullscreen();
    }
    print_state();
    while (GetMessageW( &msg, NULL, 0, 0 ))
    {
        TranslateMessage( &msg );
        DispatchMessageW( &msg );
    }
    ExitProcess( 0 );
}
