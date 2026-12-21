/*
 * xnetworking-probe: what xgameruntime.dll answers when a title asks for the
 * security information of a URL.
 *
 * libHttpClient, which Minecraft sends its web requests through, calls
 * XNetworkingQuerySecurityInformationForUrlAsync before every request and
 * every WebSocket it opens, http:// as well as https://, and waits for the
 * answer. This probe makes the same call the same way: through the runtime's
 * QueryApiImpl, the ANSI variant, on an immediate task queue, then waits on
 * the async block. For each URL it prints the HRESULT, how long the answer
 * took, the protocol flags and every thumbprint, then "probe: OK".
 *
 * Written for patch 0029 (third_party/winegdk-native5): for an http:// URL
 * the runtime sent a GET, got an answer without a certificate and
 * dereferenced the certificate anyway, so the process died before printing
 * the URL's result.
 *
 * Usage: xnetworking-probe.exe URL...
 * Build: x86_64-w64-mingw32-gcc -O2 -Wall -Wextra -Werror \
 *          -o xnetworking-probe.exe xnetworking-probe.c
 * Run it with the engine's Wine in a scratch prefix, with the engine's
 * xgameruntime.dll.threading copied next to it as the game has it. To try an
 * xgameruntime.dll of your own, put it next to it as well and set
 * WINEDLLOVERRIDES=xgameruntime=n. A DLL a Wine tree built carries the
 * "Wine builtin DLL" mark at offset 0x40, and Wine 11 will not load such a
 * DLL as native (status c0000135): blank those 16 bytes in the copy.
 */

#include <windows.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

typedef void *XTaskQueueHandle;

typedef struct XAsyncBlock
{
    XTaskQueueHandle queue;
    void *context;
    void (CALLBACK *callback)( struct XAsyncBlock *block );
    unsigned char internal[sizeof(void *) * 4];
} XAsyncBlock;

typedef struct
{
    int type;
    SIZE_T size;
    UINT8 *bytes;
} Thumbprint;

typedef struct
{
    UINT32 protocols;
    SIZE_T count;
    Thumbprint *thumbprints;
} SecurityInformation;

enum { Immediate = 3 };

/* The runtime's interfaces up to the last method used, in vtable order
 * (dlls/xgameruntime/xthread.h and xnetwork.h). */
typedef struct Threading Threading;
struct Threading
{
    const struct
    {
        void *QueryInterface, *AddRef;
        ULONG (STDMETHODCALLTYPE *Release)( Threading * );
        HRESULT (STDMETHODCALLTYPE *XAsyncGetStatus)( Threading *, XAsyncBlock *,
                                                      BOOLEAN wait );
        void *XAsyncGetResultSize, *XAsyncCancel, *XAsyncRun, *XAsyncBegin,
             *padding, *XAsyncSchedule, *XAsyncComplete, *XAsyncGetResult;
        HRESULT (STDMETHODCALLTYPE *XTaskQueueCreate)( Threading *, int work,
                                                       int completion,
                                                       XTaskQueueHandle *queue );
        void *XTaskQueueCreateComposite, *XTaskQueueGetPort,
             *XTaskQueueDuplicateHandle, *XTaskQueueDispatch;
        void (STDMETHODCALLTYPE *XTaskQueueCloseHandle)( Threading *,
                                                         XTaskQueueHandle );
    } *vtbl;
};

typedef struct Networking Networking;
struct Networking
{
    const struct
    {
        void *QueryInterface, *AddRef;
        ULONG (STDMETHODCALLTYPE *Release)( Networking * );
        void *QueryPreferredLocalUdpMultiplayerPort,
             *QueryPreferredLocalUdpMultiplayerPortAsync,
             *QueryPreferredLocalUdpMultiplayerPortAsyncResult,
             *RegisterPreferredLocalUdpMultiplayerPortChanged,
             *UnregisterPreferredLocalUdpMultiplayerPortChanged;
        HRESULT (STDMETHODCALLTYPE *QuerySecurityInformationForUrlAsync)(
                Networking *, const char *url, XAsyncBlock * );
        HRESULT (STDMETHODCALLTYPE *QuerySecurityInformationForUrlAsyncResultSize)(
                Networking *, XAsyncBlock *, SIZE_T *size );
        HRESULT (STDMETHODCALLTYPE *QuerySecurityInformationForUrlAsyncResult)(
                Networking *, XAsyncBlock *, SIZE_T size, SIZE_T *used,
                UINT8 *buffer, SecurityInformation **information );
    } *vtbl;
};

typedef HRESULT (WINAPI *InitializeApiImplFn)( ULONG gdk, ULONG gaming_services );
typedef HRESULT (WINAPI *QueryApiImplFn)( const GUID *clsid, const GUID *iid,
                                          void **out );

static const GUID threading_id =
    {0x073b7dcb, 0x1fcf, 0x4030, {0x94, 0xbe, 0xe3, 0xc9, 0xeb, 0x62, 0x34, 0x28}};
static const GUID networking_clsid =
    {0x37e56907, 0x2f10, 0x41e8, {0xb7, 0x2f, 0x36, 0xed, 0xb1, 0x85, 0x33, 0x1a}};
static const GUID networking_iid =
    {0xbf2346b2, 0x39af, 0x4658, {0xb5, 0xea, 0x44, 0x71, 0x3c, 0x7e, 0x83, 0xb3}};

static const char *thumbprint_type( int type )
{
    switch (type)
    {
    case 0: return "leaf";
    case 1: return "issuer";
    case 2: return "root";
    default: return "?";
    }
}

static void query_url( Threading *threading, Networking *networking,
                       XTaskQueueHandle queue, const char *url )
{
    SecurityInformation *information = NULL;
    SIZE_T size = 0, used = 0, i, j;
    DWORD start = GetTickCount();
    XAsyncBlock block;
    UINT8 *buffer;
    HRESULT hr;

    printf( "%s\n", url );
    memset( &block, 0, sizeof(block) );
    block.queue = queue;
    hr = networking->vtbl->QuerySecurityInformationForUrlAsync( networking, url,
                                                                &block );
    if (SUCCEEDED( hr )) hr = threading->vtbl->XAsyncGetStatus( threading, &block, TRUE );
    printf( "  status %#lx after %lu ms\n", hr, GetTickCount() - start );
    if (FAILED( hr )) return;

    hr = networking->vtbl->QuerySecurityInformationForUrlAsyncResultSize(
            networking, &block, &size );
    if (FAILED( hr ) || !size)
    {
        printf( "  result size %#lx, %lu bytes\n", hr, (unsigned long)size );
        return;
    }
    if (!(buffer = malloc( size ))) return;
    hr = networking->vtbl->QuerySecurityInformationForUrlAsyncResult(
            networking, &block, size, &used, buffer, &information );
    if (SUCCEEDED( hr ) && information)
    {
        printf( "  %lu bytes, protocols %#x, %lu thumbprint(s)\n",
                (unsigned long)used, information->protocols,
                (unsigned long)information->count );
        for (i = 0; i < information->count; i++)
        {
            printf( "    %s ", thumbprint_type( information->thumbprints[i].type ));
            for (j = 0; j < information->thumbprints[i].size; j++)
                printf( "%02x", information->thumbprints[i].bytes[j] );
            printf( "\n" );
        }
    }
    else printf( "  result %#lx\n", hr );
    free( buffer );
}

int main( int argc, char **argv )
{
    InitializeApiImplFn initialize;
    Networking *networking = NULL;
    Threading *threading = NULL;
    XTaskQueueHandle queue = NULL;
    char path[MAX_PATH];
    QueryApiImplFn query;
    HMODULE runtime;
    HRESULT hr;
    int i;

    setvbuf( stdout, NULL, _IONBF, 0 );
    if (argc < 2)
    {
        fprintf( stderr, "usage: %s URL...\n", argv[0] );
        return 2;
    }

    if (!(runtime = LoadLibraryA( "xgameruntime.dll" )))
    {
        printf( "probe: cannot load xgameruntime.dll, error %lu\n", GetLastError() );
        return 1;
    }
    GetModuleFileNameA( runtime, path, sizeof(path) );
    printf( "runtime: %s\n", path );
    initialize = (InitializeApiImplFn)(void *)GetProcAddress( runtime, "InitializeApiImpl" );
    query = (QueryApiImplFn)(void *)GetProcAddress( runtime, "QueryApiImpl" );
    if (!initialize || !query)
    {
        printf( "probe: xgameruntime.dll exports no InitializeApiImpl or QueryApiImpl\n" );
        return 1;
    }

    /* The GDK of April 2025, as dlls/xgameruntime/tests uses. */
    hr = initialize( 10001, 3181 );
    printf( "InitializeApiImpl: %#lx\n", hr );
    if (FAILED( hr = query( &threading_id, &threading_id, (void **)&threading ) ) ||
        FAILED( hr = query( &networking_clsid, &networking_iid, (void **)&networking ) ) ||
        FAILED( hr = threading->vtbl->XTaskQueueCreate( threading, Immediate,
                                                        Immediate, &queue ) ))
    {
        printf( "probe: runtime setup failed, %#lx\n", hr );
        return 1;
    }

    for (i = 1; i < argc; i++) query_url( threading, networking, queue, argv[i] );

    threading->vtbl->XTaskQueueCloseHandle( threading, queue );
    networking->vtbl->Release( networking );
    threading->vtbl->Release( threading );
    printf( "probe: OK\n" );
    return 0;
}
