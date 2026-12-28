/*
 * licensetoken-probe: how xgameruntime.dll answers a title that asks for a
 * Microsoft Store license token.
 *
 * Minecraft Dungeons calls XStoreQueryLicenseTokenAsync once its player has
 * signed in. The runtime leaves the question in the folder BOL_STORE_REQUESTS
 * names and the launcher answers it there (bol/storebroker.py). This probe is
 * both ends: it asks through the runtime's QueryApiImpl, as a title does, and
 * a thread of its own plays the launcher, with a made-up token that only it
 * would take. It needs no account and sends nothing anywhere. For each case
 * it prints what came back, then "probe: OK", or "probe: FAILED".
 *
 * Written for the xgameruntime patch that serves the license token
 * (third_party/winegdk-native5).
 *
 * Usage: licensetoken-probe.exe FOLDER      (an empty one, as Wine sees it)
 * Build: x86_64-w64-mingw32-gcc -municode -O2 -Wall -Wextra -Werror \
 *          -o licensetoken-probe.exe licensetoken-probe.c
 * Run it as xnetworking-probe.c says.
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

enum { ThreadPool = 1 };

/* The runtime's interfaces up to the last method used, in vtable order. */
typedef struct Threading Threading;
struct Threading
{
    const struct
    {
        void *QueryInterface, *AddRef;
        ULONG (STDMETHODCALLTYPE *Release)( Threading * );
        HRESULT (STDMETHODCALLTYPE *XAsyncGetStatus)( Threading *, XAsyncBlock *,
                                                      BOOLEAN wait );
        void *XAsyncGetResultSize;
        void (STDMETHODCALLTYPE *XAsyncCancel)( Threading *, XAsyncBlock * );
        void *XAsyncRun, *XAsyncBegin, *padding, *XAsyncSchedule,
             *XAsyncComplete, *XAsyncGetResult;
        HRESULT (STDMETHODCALLTYPE *XTaskQueueCreate)( Threading *, int work,
                                                       int completion,
                                                       XTaskQueueHandle *queue );
        void *XTaskQueueCreateComposite, *XTaskQueueGetPort,
             *XTaskQueueDuplicateHandle, *XTaskQueueDispatch;
        void (STDMETHODCALLTYPE *XTaskQueueCloseHandle)( Threading *,
                                                         XTaskQueueHandle );
    } *vtbl;
};

typedef struct Store Store;
struct Store
{
    const struct
    {
        void *before[43];
        HRESULT (STDMETHODCALLTYPE *QueryLicenseTokenAsync)( Store *, void *context,
                const char **products, SIZE_T count, const char *string, XAsyncBlock * );
        HRESULT (STDMETHODCALLTYPE *QueryLicenseTokenResultSize)( Store *, XAsyncBlock *,
                SIZE_T *size );
        HRESULT (STDMETHODCALLTYPE *QueryLicenseTokenResult)( Store *, XAsyncBlock *,
                SIZE_T size, char *result );
    } *vtbl;
};

typedef HRESULT (WINAPI *InitializeApiImplFn)( ULONG gdk, ULONG gaming_services );
typedef HRESULT (WINAPI *QueryApiImplFn)( const GUID *clsid, const GUID *iid,
                                          void **out );

static const GUID threading_id =
    {0x073b7dcb, 0x1fcf, 0x4030, {0x94, 0xbe, 0xe3, 0xc9, 0xeb, 0x62, 0x34, 0x28}};
/* The runtime tells the Store's classes by the first part alone. */
static const GUID store_id = {0x0dd112ac, 0, 0, {0}};

static const char expected[] = "license-token\n2\n9P8MK4NC0LJB\nABC123\na nonce\nof two lines";
static const char token[] = "made.up.token";

static Threading *threading;
static Store *store;
static XTaskQueueHandle queue;
static WCHAR folder[MAX_PATH];
static LONG completions, requests_as_expected;

static void CALLBACK completed( XAsyncBlock *block )
{
    (void)block;
    InterlockedIncrement( &completions );
}

/* The launcher's part: answers one request with `answer`. */
static DWORD CALLBACK launcher( void *answer )
{
    WCHAR pattern[MAX_PATH], path[MAX_PATH + 32], staged[MAX_PATH + 32], *dot;
    WIN32_FIND_DATAW found;
    char text[256];
    DWORD size, tries;
    HANDLE find, file;

    swprintf( pattern, MAX_PATH, L"%ls\\*.request", folder );
    for (tries = 0; (find = FindFirstFileW( pattern, &found )) == INVALID_HANDLE_VALUE; tries++)
    {
        if (tries == 200) return 1;
        Sleep( 10 );
    }
    FindClose( find );
    swprintf( path, MAX_PATH + 32, L"%ls\\%ls", folder, found.cFileName );
    file = CreateFileW( path, GENERIC_READ, FILE_SHARE_READ, NULL, OPEN_EXISTING, 0, NULL );
    if (file == INVALID_HANDLE_VALUE) return 1;
    if (ReadFile( file, text, sizeof(text), &size, NULL ) && size == sizeof(expected) - 1 &&
        !memcmp( text, expected, size ))
        InterlockedIncrement( &requests_as_expected );
    CloseHandle( file );
    DeleteFileW( path );

    Sleep( 300 );       /* Microsoft takes a moment */
    dot = wcsrchr( path, '.' );
    wcscpy( dot, L".answer" );
    swprintf( staged, MAX_PATH + 32, L"%ls\\staged", folder );
    file = CreateFileW( staged, GENERIC_WRITE, 0, NULL, CREATE_ALWAYS, 0, NULL );
    if (file == INVALID_HANDLE_VALUE) return 1;
    WriteFile( file, answer, strlen( answer ), &size, NULL );
    CloseHandle( file );
    return !MoveFileW( staged, path );
}

static BOOL folder_is_empty( void )
{
    WCHAR pattern[MAX_PATH];
    WIN32_FIND_DATAW found;
    BOOL empty = TRUE;
    HANDLE find;

    swprintf( pattern, MAX_PATH, L"%ls\\*", folder );
    if ((find = FindFirstFileW( pattern, &found )) == INVALID_HANDLE_VALUE) return TRUE;
    do if (wcscmp( found.cFileName, L"." ) && wcscmp( found.cFileName, L".." )) empty = FALSE;
    while (FindNextFileW( find, &found ));
    FindClose( find );
    return empty;
}

/* Asks once. `answer` is the launcher's, NULL for none; `cancel` gives up. */
static HRESULT ask( const char *answer, BOOL cancel, char *result, SIZE_T result_size )
{
    const char *products[] = { "9P8MK4NC0LJB", "ABC123" };
    HANDLE thread = NULL;
    XAsyncBlock block;
    SIZE_T size = 0;
    HRESULT hr;

    memset( &block, 0, sizeof(block) );
    block.queue = queue;
    block.callback = completed;
    if (answer) thread = CreateThread( NULL, 0, launcher, (void *)answer, 0, NULL );
    hr = store->vtbl->QueryLicenseTokenAsync( store, NULL, products, 2,
                                              "a nonce\nof two lines", &block );
    if (SUCCEEDED( hr ))
    {
        if (cancel)
        {
            Sleep( 250 );
            threading->vtbl->XAsyncCancel( threading, &block );
        }
        hr = threading->vtbl->XAsyncGetStatus( threading, &block, TRUE );
    }
    if (thread)
    {
        WaitForSingleObject( thread, 5000 );
        CloseHandle( thread );
    }
    if (SUCCEEDED( hr )) hr = store->vtbl->QueryLicenseTokenResultSize( store, &block, &size );
    if (SUCCEEDED( hr ) && size > result_size) hr = E_NOT_SUFFICIENT_BUFFER;
    if (SUCCEEDED( hr )) hr = store->vtbl->QueryLicenseTokenResult( store, &block, size, result );
    if (SUCCEEDED( hr ) && size != strlen( result ) + 1) hr = E_UNEXPECTED;
    Sleep( 200 );       /* the completion callback, and the cleanup */
    return hr;
}

static int check( const char *what, BOOL ok, HRESULT hr )
{
    printf( "%-34s %s (%#lx)\n", what, ok ? "ok" : "WRONG", hr );
    fflush( stdout );
    return !ok;
}

int wmain( int argc, WCHAR **argv )
{
    const char *one = "9P8MK4NC0LJB", *bad = "../x";
    InitializeApiImplFn initialize;
    QueryApiImplFn query;
    char result[256] = "";
    XAsyncBlock block;
    HMODULE runtime;
    HRESULT hr;
    int wrong = 0;

    if (argc != 2 || wcslen( argv[1] ) >= MAX_PATH - 64)
    {
        fprintf( stderr, "usage: licensetoken-probe FOLDER\n" );
        return 2;
    }
    wcscpy( folder, argv[1] );
    if (!(runtime = LoadLibraryW( L"xgameruntime.dll" )))
    {
        fprintf( stderr, "probe: no xgameruntime.dll, error %lu\n", GetLastError() );
        return 1;
    }
    initialize = (InitializeApiImplFn)(void *)GetProcAddress( runtime, "InitializeApiImpl" );
    query = (QueryApiImplFn)(void *)GetProcAddress( runtime, "QueryApiImpl" );
    if (initialize) initialize( 0, 0 );
    if (!query || FAILED( hr = query( &threading_id, &threading_id, (void **)&threading ) ) ||
        FAILED( hr = query( &store_id, &store_id, (void **)&store ) ) ||
        FAILED( hr = threading->vtbl->XTaskQueueCreate( threading, ThreadPool, ThreadPool, &queue ) ))
    {
        fprintf( stderr, "probe: the runtime did not start\n" );
        return 1;
    }

    SetEnvironmentVariableW( L"BOL_STORE_REQUESTS", NULL );
    hr = ask( NULL, FALSE, result, sizeof(result) );
    wrong += check( "without a launcher", FAILED( hr ), hr );

    SetEnvironmentVariableW( L"BOL_STORE_REQUESTS", folder );
    memset( &block, 0, sizeof(block) );
    hr = store->vtbl->QueryLicenseTokenAsync( store, NULL, &bad, 1, "x", &block );
    wrong += check( "a product id that is none", hr == E_INVALIDARG, hr );
    hr = store->vtbl->QueryLicenseTokenAsync( store, NULL, &one, 1, "", &block );
    wrong += check( "an empty string", hr == E_INVALIDARG, hr );

    completions = 0;
    hr = ask( "ok\nmade.up.token", FALSE, result, sizeof(result) );
    wrong += check( "a token", SUCCEEDED( hr ) && !strcmp( result, token ), hr );
    wrong += check( "the request the launcher read", requests_as_expected == 1, S_OK );
    wrong += check( "one completion", completions == 1, S_OK );

    hr = ask( "error\n", FALSE, result, sizeof(result) );
    wrong += check( "a refusal", FAILED( hr ) && completions == 2, hr );
    hr = ask( "ok\n", FALSE, result, sizeof(result) );
    wrong += check( "an answer without a token", FAILED( hr ), hr );
    hr = ask( NULL, TRUE, result, sizeof(result) );
    wrong += check( "a title that gives up", hr == E_ABORT, hr );
    wrong += check( "nothing left in the folder", folder_is_empty(), S_OK );

    threading->vtbl->XTaskQueueCloseHandle( threading, queue );
    puts( wrong ? "probe: FAILED" : "probe: OK" );
    return wrong != 0;
}
