/* services — asks the runtime what Minecraft Dungeons II asks of it (#537).
 *
 *   services.exe runtime again|new   the classes, the user, the saves
 *   services.exe token URL           a token for that address, on stdout
 *   services.exe http PORT           WinHTTP against services.py's server
 *
 * The runtime answers with more when WINEGDK_TITLE_SERVICES=1, which the
 * launcher sets for that game alone. So "runtime" is run with it and without,
 * and without it every answer must be the one Minecraft has always had.
 * services.py signs an account in that only exists here. "again" is a second
 * run in the same prefix: the saves of the first must be there.
 *
 * Build: x86_64-w64-mingw32-gcc -O2 services.c -o services.exe -lwinhttp
 */
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <winhttp.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#ifndef WINHTTP_FLAG_AUTOMATIC_CHUNKING
#define WINHTTP_FLAG_AUTOMATIC_CHUNKING 0x00000200
#endif
#ifndef WINHTTP_OPTION_IPV6_FAST_FALLBACK
#define WINHTTP_OPTION_IPV6_FAST_FALLBACK 140
#endif
#ifndef WINHTTP_OPTION_DECOMPRESSION
#define WINHTTP_OPTION_DECOMPRESSION 118
#endif

#define XUID 2533274790000001ull

typedef void *XTaskQueueHandle;

typedef struct XAsyncBlock
{
    XTaskQueueHandle queue;
    void *context;
    void (CALLBACK *callback)( struct XAsyncBlock *block );
    unsigned char internal[sizeof(void *) * 4];
} XAsyncBlock;

enum { Manual = 0, ThreadPool = 1 };
enum { Completion = 1 };

/* A runtime interface: its methods are called by their place in the vtable. */
typedef struct { void **vtbl; } object;
#define CALL(type, obj, slot) ((type)(obj)->vtbl[slot])

typedef HRESULT (WINAPI *init_fn)( ULONG gdk, ULONG gaming_services );
typedef HRESULT (WINAPI *query_fn)( const GUID *clsid, const GUID *iid, void **out );
typedef HRESULT (WINAPI *status_fn)( object *, XAsyncBlock *, BOOLEAN wait );
typedef HRESULT (WINAPI *create_queue_fn)( object *, int work, int completion, XTaskQueueHandle * );
typedef BOOLEAN (WINAPI *dispatch_fn)( object *, XTaskQueueHandle, int port, UINT32 timeout );
typedef void (WINAPI *close_queue_fn)( object *, XTaskQueueHandle );
typedef HRESULT (WINAPI *register_fn)( object *, XTaskQueueHandle, void *context, void *callback, UINT64 *token );
typedef BOOLEAN (WINAPI *unregister_fn)( object *, UINT64 token, BOOLEAN wait );
typedef HRESULT (WINAPI *async_fn)( object *, XAsyncBlock * );
typedef HRESULT (WINAPI *async_out_fn)( object *, XAsyncBlock *, void *out );
typedef HRESULT (WINAPI *out_fn)( object *, void *out );

static const GUID threading_id = {0x073b7dcb, 0x1fcf, 0x4030, {0x94,0xbe,0xe3,0xc9,0xeb,0x62,0x34,0x28}};
static const GUID networking_clsid = {0x37e56907, 0x2f10, 0x41e8, {0xb7,0x2f,0x36,0xed,0xb1,0x85,0x33,0x1a}};
static const GUID networking_iid = {0xbf2346b2, 0x39af, 0x4658, {0xb5,0xea,0x44,0x71,0x3c,0x7e,0x83,0xb3}};
static const GUID user_clsid = {0x01acd177, 0x91f9, 0x4763, {0xa3,0x8e,0xcc,0xbb,0x55,0xce,0x32,0xe0}};
static const GUID user_iid = {0xeb9bf948, 0x18dc, 0x4d82, {0xbb,0xcc,0x40,0xe0,0xa8,0x09,0xc4,0xc0}};
static const GUID store_id = {0x0dd112ac, 0, 0, {0}};
static const GUID error_id = {0x8ca467f7, 0x22e8, 0x4096, {0x84,0x56,0xbb,0x8a,0xa1,0x3f,0x79,0xd8}};
static const GUID protocol_clsid = {0x95fd18d2, 0x74dd, 0x4d7c, {0xaa,0x1b,0x0b,0x51,0x82,0x76,0x65,0xd6}};
static const GUID protocol_iid = {0x026b010c, 0x06c3, 0x4cdd, {0xbb,0xcb,0x43,0xf2,0x29,0xdb,0x1c,0xff}};
static const GUID storage_id = {0xf4faf4d4, 0x2d04, 0x4fce, {0xb3,0xe0,0x47,0x4a,0x71,0x3a,0x3e,0x84}};
static const GUID save_clsid = {0x704c3f58, 0xe629, 0x4cc2, {0xb1,0x97,0x30,0x51,0x1b,0x99,0x6f,0xe2}};
static const GUID save_iid = {0x1bfff3af, 0xf14a, 0x40a3, {0x8e,0x35,0x9a,0xda,0x90,0x65,0x93,0xf9}};

static query_fn query_api;
static object *threading, *users, *networking, *store;
static BOOL title;      /* WINEGDK_TITLE_SERVICES=1 */
static int wrong;

static void check( const char *what, BOOL ok, HRESULT hr )
{
    printf( "%-5s %s (%#lx)\n", ok ? "ok" : "WRONG", what, hr );
    fflush( stdout );
    if (!ok) wrong++;
}

static HRESULT finish( XAsyncBlock *block )
{
    return CALL( status_fn, threading, 3 )( threading, block, TRUE );
}

static BOOL start_runtime( void )
{
    HMODULE runtime = LoadLibraryA( "xgameruntime.dll" );
    init_fn init;

    if (!runtime) return FALSE;
    init = (init_fn)(void *)GetProcAddress( runtime, "InitializeApiImpl" );
    query_api = (query_fn)(void *)GetProcAddress( runtime, "QueryApiImpl" );
    if (!init || !query_api) return FALSE;
    init( 10001, 3181 );
    return SUCCEEDED( query_api( &threading_id, &threading_id, (void **)&threading ) ) &&
           SUCCEEDED( query_api( &user_clsid, &user_iid, (void **)&users ) ) &&
           SUCCEEDED( query_api( &networking_clsid, &networking_iid, (void **)&networking ) ) &&
           SUCCEEDED( query_api( &store_id, &store_id, (void **)&store ) );
}

/* ---- the user ---- */

typedef HRESULT (WINAPI *add_fn)( object *, int options, XAsyncBlock * );
typedef HRESULT (WINAPI *add_by_id_fn)( object *, UINT64 xuid, XAsyncBlock * );
typedef HRESULT (WINAPI *user_id_fn)( object *, void *user, UINT64 *id );

static HRESULT sign_in( void **user )
{
    XAsyncBlock block = { 0 };
    HRESULT hr = CALL( add_fn, users, 7 )( users, 1, &block );
    if (SUCCEEDED( hr )) hr = finish( &block );
    if (SUCCEEDED( hr )) hr = CALL( async_out_fn, users, 8 )( users, &block, user );
    return hr;
}

static HRESULT add_by_id( UINT64 xuid, void **user )
{
    XAsyncBlock block = { 0 };
    HRESULT hr = CALL( add_by_id_fn, users, 37 )( users, xuid, &block );
    if (SUCCEEDED( hr )) hr = finish( &block );
    if (SUCCEEDED( hr )) hr = CALL( async_out_fn, users, 38 )( users, &block, user );
    return hr;
}

static void check_users( void **user )
{
    void *other = NULL;
    UINT64 xuid = 0;
    HRESULT hr;

    hr = add_by_id( XUID, &other );
    check( "the account by its ID, before it has signed in", hr == (title ? E_ABORT : E_NOTIMPL), hr );
    hr = sign_in( user );
    if (SUCCEEDED( hr )) hr = CALL( user_id_fn, users, 11 )( users, *user, &xuid );
    check( "signing in", SUCCEEDED( hr ) && xuid == XUID, hr );
    if (FAILED( hr )) return;
    xuid = 0;
    hr = add_by_id( XUID, &other );
    if (title && SUCCEEDED( hr )) hr = CALL( user_id_fn, users, 11 )( users, other, &xuid );
    check( "the account by its ID", title ? hr == S_OK && xuid == XUID : hr == E_NOTIMPL, hr );
    hr = add_by_id( XUID + 1, &other );
    check( "another account by its ID", hr == (title ? E_ABORT : E_NOTIMPL), hr );
}

/* ---- events ---- */

struct event
{
    LONG count, over;
    DWORD thread;
    int kind;
    DWORD duration;         /* how long the title takes over it */
    UINT64 token;           /* unregistered from inside when set */
    object *unregister_from;
    int unregister_slot;
    HANDLE started;
};

static void note_event( struct event *event, int kind )
{
    event->thread = GetCurrentThreadId();
    event->kind = kind;
    InterlockedIncrement( &event->count );
    if (event->started) SetEvent( event->started );
    if (event->unregister_from)
        CALL( unregister_fn, event->unregister_from, event->unregister_slot )( event->unregister_from,
                                                                              event->token, TRUE );
    Sleep( event->duration );
    InterlockedIncrement( &event->over );
}

static void CALLBACK user_changed( void *context, UINT64 local_id, int kind )
{
    (void)local_id;
    note_event( context, kind );
}

static void CALLBACK hint_changed( void *context, const void *hint )
{
    note_event( context, hint ? 1 : -1 );
}

/* One of the runtime's two registrations: the user's (33, 34 in its vtable) and the connectivity hint's. */
static void check_events( const char *name, object *from, int slot, void *callback, int kind )
{
    HANDLE started = CreateEventA( NULL, FALSE, FALSE, NULL );
    XTaskQueueHandle queue = NULL;
    struct event event;
    char what[128];
    UINT64 token;
    BOOL ok;
    HRESULT hr;

    CALL( create_queue_fn, threading, 12 )( threading, Manual, Manual, &queue );
    memset( &event, 0, sizeof(event) );
    token = 0;
    hr = CALL( register_fn, from, slot )( from, queue, &event, callback, &token );
    sprintf( what, "%s: comes on the title's queue", name );
    ok = hr == S_OK && token && !event.count;
    while (CALL( dispatch_fn, threading, 16 )( threading, queue, Completion, 200 )) ;
    check( what, ok && event.count == 1 && event.kind == kind && event.thread == GetCurrentThreadId(), hr );
    sprintf( what, "%s: unregistered", name );
    check( what, CALL( unregister_fn, from, slot + 1 )( from, token, TRUE ), S_OK );

    memset( &event, 0, sizeof(event) );
    hr = CALL( register_fn, from, slot )( from, queue, &event, callback, &token );
    CALL( unregister_fn, from, slot + 1 )( from, token, FALSE );
    while (CALL( dispatch_fn, threading, 16 )( threading, queue, Completion, 200 )) ;
    sprintf( what, "%s: not after the title has unregistered", name );
    check( what, hr == S_OK && !event.count, hr );
    CALL( close_queue_fn, threading, 17 )( threading, queue );

    memset( &event, 0, sizeof(event) );
    event.started = started;
    hr = CALL( register_fn, from, slot )( from, NULL, &event, callback, &token );
    ok = !WaitForSingleObject( started, 5000 );
    CALL( unregister_fn, from, slot + 1 )( from, token, TRUE );
    sprintf( what, "%s: comes without a queue too", name );
    check( what, ok && hr == S_OK && event.count == 1, hr );

    CALL( create_queue_fn, threading, 12 )( threading, ThreadPool, ThreadPool, &queue );
    memset( &event, 0, sizeof(event) );
    event.started = started;
    event.duration = 500;
    hr = CALL( register_fn, from, slot )( from, queue, &event, callback, &token );
    ok = !WaitForSingleObject( started, 5000 );
    CALL( unregister_fn, from, slot + 1 )( from, token, TRUE );
    sprintf( what, "%s: unregistering waits for the callback", name );
    check( what, ok && hr == S_OK && event.over == 1, hr );

    /* The token is known before the callback only if the queue waits, so this one is dispatched here. */
    CALL( close_queue_fn, threading, 17 )( threading, queue );
    CALL( create_queue_fn, threading, 12 )( threading, Manual, Manual, &queue );
    memset( &event, 0, sizeof(event) );
    event.unregister_from = from;
    event.unregister_slot = slot + 1;
    hr = CALL( register_fn, from, slot )( from, queue, &event, callback, &event.token );
    while (CALL( dispatch_fn, threading, 16 )( threading, queue, Completion, 200 )) ;
    sprintf( what, "%s: the callback may unregister", name );
    check( what, hr == S_OK && event.over == 1, hr );
    CALL( close_queue_fn, threading, 17 )( threading, queue );
    CloseHandle( started );
}

/* What Minecraft has always had: no event for the user, and the hint while it registers, on no queue. */
static void check_no_events( void )
{
    XTaskQueueHandle queue = NULL;
    struct event event;
    UINT64 token = 0;
    LONG at_once;
    HRESULT hr;

    CALL( create_queue_fn, threading, 12 )( threading, Manual, Manual, &queue );
    memset( &event, 0, sizeof(event) );
    hr = CALL( register_fn, users, 33 )( users, queue, &event, user_changed, &token );
    while (CALL( dispatch_fn, threading, 16 )( threading, queue, Completion, 200 )) ;
    check( "the user: no event", hr == S_OK && token && !event.count, hr );
    CALL( unregister_fn, users, 34 )( users, token, TRUE );

    memset( &event, 0, sizeof(event) );
    hr = CALL( register_fn, networking, 16 )( networking, queue, &event, hint_changed, &token );
    at_once = event.count;
    while (CALL( dispatch_fn, threading, 16 )( threading, queue, Completion, 200 )) ;
    check( "the network: its state at once", hr == S_OK && at_once == 1 && event.count == 1, hr );
    CALL( close_queue_fn, threading, 17 )( threading, queue );
}

/* ---- the port and the add-ons ---- */

static void check_port( void )
{
    XAsyncBlock block = { 0 };
    UINT16 port = 0;
    HRESULT hr;

    hr = CALL( out_fn, networking, 3 )( networking, &port );
    check( "the multiplayer port", title ? hr == S_OK && port == 3074 : hr == E_NOTIMPL && !port, hr );
    port = 0;
    hr = CALL( async_fn, networking, 4 )( networking, &block );
    if (title && SUCCEEDED( hr )) hr = finish( &block );
    if (title && SUCCEEDED( hr )) hr = CALL( async_out_fn, networking, 5 )( networking, &block, &port );
    check( "the multiplayer port, asked for in the background",
           title ? hr == S_OK && port == 3074 : hr == E_NOTIMPL && !port, hr );
}

static void check_add_ons( void )
{
    typedef HRESULT (WINAPI *start_fn)( object *, void *context, XAsyncBlock * );
    typedef HRESULT (WINAPI *result_fn)( object *, XAsyncBlock *, UINT32 count, void *licenses );
    XAsyncBlock block = { 0 };
    UINT32 count = 99;
    HRESULT hr;

    hr = CALL( start_fn, store, 55 )( store, store, &block );
    if (title && SUCCEEDED( hr )) hr = finish( &block );
    if (title && SUCCEEDED( hr )) hr = CALL( async_out_fn, store, 56 )( store, &block, &count );
    if (title && SUCCEEDED( hr )) hr = CALL( result_fn, store, 57 )( store, &block, 0, NULL );
    check( "the licences of add-ons", title ? hr == S_OK && !count : hr == E_NOTIMPL && count == 99, hr );
    hr = CALL( out_fn, store, 4 )( store, store );
    check( "closing the Store", hr == S_OK, hr );
}

/* ---- the classes ---- */

static object *service( const char *name, const GUID *clsid, const GUID *iid )
{
    object *out = NULL;
    HRESULT hr = query_api( clsid, iid, (void **)&out );
    check( name, title ? hr == S_OK && out : hr == E_NOTIMPL && !out, hr );
    return SUCCEEDED( hr ) ? out : NULL;
}

static void check_storage( object *storage )
{
    typedef HRESULT (WINAPI *path_fn)( object *, SIZE_T size, char *path, SIZE_T *used );
    char path[MAX_PATH] = "";
    SIZE_T size = 0, used = 0;
    HRESULT hr;

    hr = CALL( out_fn, storage, 3 )( storage, &size );
    if (SUCCEEDED( hr ) && size <= sizeof(path)) hr = CALL( path_fn, storage, 4 )( storage, size, path, &used );
    check( "a folder of the title's own", hr == S_OK && used == size && size == strlen( path ) + 1 &&
           GetFileAttributesA( path ) != INVALID_FILE_ATTRIBUTES, hr );
}

/* ---- the saves ---- */

typedef struct { const char *name; UINT32 size; } blob_info;
typedef struct { blob_info info; BYTE *data; } blob;
typedef struct { const char *name, *display; UINT32 blobs; UINT64 size; INT64 modified; BOOLEAN sync; } container_info;

typedef HRESULT (WINAPI *provider_fn)( object *, void *user, const char *configuration, BOOLEAN sync, void **out );
typedef HRESULT (WINAPI *named_fn)( object *, void *of, const char *name, void **out );
typedef HRESULT (WINAPI *write_fn)( object *, void *update, const char *name, const void *data, SIZE_T size );
typedef HRESULT (WINAPI *delete_fn)( object *, void *from, const char *name );
typedef HRESULT (WINAPI *enumerate_fn)( object *, void *of, void *context, void *callback );
typedef HRESULT (WINAPI *read_fn)( object *, void *container, const char **names, UINT32 *count, SIZE_T size, blob * );
typedef HRESULT (WINAPI *read_async_fn)( object *, void *container, const char **names, UINT32 count, XAsyncBlock * );
typedef HRESULT (WINAPI *read_result_fn)( object *, XAsyncBlock *, SIZE_T size, blob *, UINT32 *count );
typedef HRESULT (WINAPI *on_fn)( object *, void *handle );
typedef HRESULT (WINAPI *submit_fn)( object *, void *update, XAsyncBlock * );
typedef HRESULT (WINAPI *quota_fn)( object *, void *provider, INT64 *left );
typedef void (WINAPI *close_fn)( object *, void *handle );

static const char configuration[] = "00000000-0000-0000-0000-000000537000";
static const char odd_name[] = "a/b:c d.\xc3\xa9";

struct listing { char names[512]; UINT32 count; UINT64 size; };

static BOOLEAN CALLBACK list_blob( const blob_info *info, struct listing *listing )
{
    sprintf( listing->names + strlen( listing->names ), "%s|", info->name );
    listing->size += info->size;
    listing->count++;
    return TRUE;
}

static BOOLEAN CALLBACK list_container( const container_info *info, struct listing *listing )
{
    sprintf( listing->names + strlen( listing->names ), "%s|", info->name );
    listing->size += info->size;
    listing->count++;
    return TRUE;
}

/* Does the container hold this blob, whichever way it is read? */
static BOOL holds( object *save, void *container, const char *name, const char *data )
{
    char buffer[512];
    blob *blobs = (blob *)buffer;
    XAsyncBlock block = { 0 };
    UINT32 count = 1;
    HRESULT hr;
    BOOL ok;

    hr = CALL( read_fn, save, 20 )( save, container, &name, &count, sizeof(buffer), blobs );
    ok = hr == S_OK && count == 1 && !strcmp( blobs[0].info.name, name ) &&
         blobs[0].info.size == strlen( data ) && !memcmp( blobs[0].data, data, strlen( data ) );
    memset( buffer, 0, sizeof(buffer) );
    count = 0;
    hr = CALL( read_async_fn, save, 21 )( save, container, &name, 1, &block );
    if (SUCCEEDED( hr )) hr = finish( &block );
    if (SUCCEEDED( hr )) hr = CALL( read_result_fn, save, 22 )( save, &block, sizeof(buffer), blobs, &count );
    return ok && hr == S_OK && count == 1 && !strcmp( blobs[0].info.name, name ) &&
           blobs[0].info.size == strlen( data ) && !memcmp( blobs[0].data, data, strlen( data ) );
}

static void check_saves( object *save, void *user, BOOL again )
{
    char folder[MAX_PATH], path[MAX_PATH + 64], name[256];
    void *provider = NULL, *nobody = NULL, *container = NULL, *update = NULL;
    XAsyncBlock block = { 0 };
    struct listing listing;
    const char *missing = "missing";
    INT64 left = 0;
    UINT32 count;
    HANDLE file;
    blob none;
    HRESULT hr;

    hr = CALL( provider_fn, save, 3 )( save, user, configuration, FALSE, &provider );
    check( "saves: opened", hr == S_OK && provider, hr );
    if (FAILED( hr )) return;
    CALL( close_fn, save, 6 )( save, provider );
    provider = NULL;
    hr = CALL( HRESULT (WINAPI *)( object *, void *, const char *, BOOLEAN, XAsyncBlock * ), save, 4 )(
            save, user, configuration, FALSE, &block );
    if (SUCCEEDED( hr )) hr = finish( &block );
    if (SUCCEEDED( hr )) hr = CALL( async_out_fn, save, 5 )( save, &block, &provider );
    check( "saves: opened in the background", hr == S_OK && provider, hr );
    if (FAILED( hr )) return;

    hr = CALL( named_fn, save, 16 )( save, provider, "settings", &container );
    check( "saves: a container", hr == S_OK && container, hr );
    if (FAILED( hr )) return;
    check( again ? "saves: the first run's are there" : "saves: none yet",
           holds( save, container, "kept", "from the first run" ) == again, S_OK );

    /* The title closes everything as soon as the update is on its way. */
    memset( &block, 0, sizeof(block) );
    CALL( named_fn, save, 23 )( save, container, "Settings", &update );
    CALL( write_fn, save, 25 )( save, update, "twice", "the older one", 13 );
    CALL( write_fn, save, 25 )( save, update, odd_name, "odd", 3 );
    CALL( write_fn, save, 25 )( save, update, "kept", "from the first run", 18 );
    CALL( write_fn, save, 25 )( save, update, "twice", "newer", 5 );
    CALL( write_fn, save, 25 )( save, update, "empty", NULL, 0 );
    hr = CALL( submit_fn, save, 28 )( save, update, &block );
    CALL( close_fn, save, 24 )( save, update );
    CALL( close_fn, save, 17 )( save, container );
    if (SUCCEEDED( hr )) hr = finish( &block );
    if (SUCCEEDED( hr )) hr = CALL( async_fn, save, 29 )( save, &block );
    check( "saves: written", hr == S_OK, hr );

    CALL( named_fn, save, 16 )( save, provider, "settings", &container );
    check( "saves: the last of two writes stays", holds( save, container, "twice", "newer" ), S_OK );
    check( "saves: a name no file could have", holds( save, container, odd_name, "odd" ), S_OK );
    check( "saves: an empty one", holds( save, container, "empty", "" ), S_OK );
    memset( &listing, 0, sizeof(listing) );
    hr = CALL( enumerate_fn, save, 18 )( save, container, &listing, list_blob );
    check( "saves: all listed", hr == S_OK && listing.count == 4 && listing.size == 26 &&
           strstr( listing.names, odd_name ), hr );
    count = 1;
    hr = CALL( read_fn, save, 20 )( save, container, &missing, &count, sizeof(none), &none );
    check( "saves: one that is not there", hr == (HRESULT)0x80830008, hr );
    count = 0;
    hr = CALL( read_fn, save, 20 )( save, container, NULL, &count, sizeof(none), &none );
    check( "saves: a buffer that is too small", hr == (HRESULT)0x80830007, hr );
    hr = CALL( quota_fn, save, 7 )( save, provider, &left );
    check( "saves: the room left", hr == S_OK && left == 256 * 1024 * 1024 - 26, hr );

    /* What a title that was stopped while it saved leaves behind. */
    GetEnvironmentVariableA( "LOCALAPPDATA", folder, sizeof(folder) );
    sprintf( folder + strlen( folder ), "\\XGameSave\\%s\\%I64u", configuration, XUID );
    sprintf( path, "%s\\.staging-settings", folder );
    CreateDirectoryA( path, NULL );
    strcat( path, "\\half" );
    file = CreateFileA( path, GENERIC_WRITE, 0, NULL, CREATE_ALWAYS, 0, NULL );
    check( "saves: the account has a folder of its own", file != INVALID_HANDLE_VALUE, S_OK );
    CloseHandle( file );
    memset( &listing, 0, sizeof(listing) );
    hr = CALL( enumerate_fn, save, 14 )( save, provider, &listing, list_container );
    check( "saves: half of one is none", hr == S_OK && !strcmp( listing.names, "settings|" ), hr );
    CALL( named_fn, save, 23 )( save, container, "Settings", &update );
    CALL( delete_fn, save, 26 )( save, update, "empty" );
    CALL( delete_fn, save, 26 )( save, update, "never there" );
    hr = CALL( on_fn, save, 27 )( save, update );
    CALL( close_fn, save, 24 )( save, update );
    memset( &listing, 0, sizeof(listing) );
    CALL( enumerate_fn, save, 18 )( save, container, &listing, list_blob );
    check( "saves: one deleted", hr == S_OK && listing.count == 3 && !strstr( listing.names, "empty" ), hr );
    check( "saves: nor does the half stay", GetFileAttributesA( path ) == INVALID_FILE_ATTRIBUTES, S_OK );
    CALL( close_fn, save, 17 )( save, container );

    hr = CALL( provider_fn, save, 3 )( save, NULL, configuration, FALSE, &nobody );
    memset( &listing, 0, sizeof(listing) );
    if (SUCCEEDED( hr )) hr = CALL( enumerate_fn, save, 14 )( save, nobody, &listing, list_container );
    check( "saves: another account sees none of them", hr == S_OK && !listing.count, hr );
    if (nobody) CALL( close_fn, save, 6 )( save, nobody );

    memset( name, 'n', sizeof(name) );
    name[sizeof(name) - 1] = 0;
    container = NULL;
    hr = CALL( named_fn, save, 16 )( save, provider, name, &container );
    check( "saves: a name that is too long", hr == (HRESULT)0x80830001 && !container, hr );

    CALL( named_fn, save, 16 )( save, provider, "old", &container );
    CALL( named_fn, save, 23 )( save, container, "Old", &update );
    CALL( write_fn, save, 25 )( save, update, "x", "x", 1 );
    CALL( on_fn, save, 27 )( save, update );
    CALL( close_fn, save, 24 )( save, update );
    CALL( close_fn, save, 17 )( save, container );
    hr = CALL( delete_fn, save, 10 )( save, provider, "old" );
    memset( &listing, 0, sizeof(listing) );
    CALL( enumerate_fn, save, 14 )( save, provider, &listing, list_container );
    check( "saves: a container deleted", hr == S_OK && !strcmp( listing.names, "settings|" ), hr );
    CALL( close_fn, save, 6 )( save, provider );
}

static int check_runtime( BOOL again )
{
    object *storage, *save;
    void *user = NULL;

    check_users( &user );
    check_port();
    if (title)
    {
        check_events( "the user", users, 33, user_changed, 0 );
        check_events( "the network", networking, 16, hint_changed, 1 );
    }
    else check_no_events();
    check_add_ons();
    service( "XError", &error_id, &error_id );
    service( "XGameProtocol", &protocol_clsid, &protocol_iid );
    storage = service( "XPersistentLocalStorage", &storage_id, &storage_id );
    save = service( "XGameSave", &save_clsid, &save_iid );
    if (storage) check_storage( storage );
    if (save && user) check_saves( save, user, again );
    return wrong;
}

/* ---- a token ---- */

static int print_token( const char *url )
{
    typedef HRESULT (WINAPI *token_fn)( object *, void *user, int options, const char *method, const char *url,
                                        SIZE_T count, const void *headers, SIZE_T size, const void *body,
                                        XAsyncBlock * );
    typedef HRESULT (WINAPI *token_result_fn)( object *, XAsyncBlock *, SIZE_T size, void *buffer, void **data,
                                               SIZE_T *used );
    struct { SIZE_T token_size, signature_size; const char *token, *signature; } *data = NULL;
    XAsyncBlock block = { 0 };
    SIZE_T size = 0, used = 0;
    void *user = NULL, *buffer;
    HRESULT hr;

    if (FAILED( hr = sign_in( &user ) )) goto done;
    if (FAILED( hr = CALL( token_fn, users, 23 )( users, user, 0, "GET", url, 0, NULL, 0, NULL, &block ) )) goto done;
    if (FAILED( hr = finish( &block ) )) goto done;
    if (FAILED( hr = CALL( async_out_fn, users, 24 )( users, &block, &size ) )) goto done;
    if (!(buffer = malloc( size ))) return 1;
    if (FAILED( hr = CALL( token_result_fn, users, 25 )( users, &block, size, buffer, (void **)&data, &used ) )) goto done;
    printf( "token %s\n", data->token );
done:
    printf( "status %#lx\n", hr );
    return FAILED( hr );
}

/* ---- WinHTTP ---- */

static HINTERNET connection;

static HINTERNET open_request( const WCHAR *verb, const WCHAR *path, DWORD flags )
{
    return WinHttpOpenRequest( connection, verb, path, NULL, NULL, NULL, flags );
}

static BOOL write_body( HINTERNET request, const char *text )
{
    DWORD written = 0;
    return WinHttpWriteData( request, text, strlen( text ), &written ) && written == strlen( text );
}

/* services.py answers with what it was sent. */
static BOOL answered( HINTERNET request, const char *expected )
{
    char text[512] = "";
    DWORD size = 0, used = 0;

    if (!WinHttpReceiveResponse( request, NULL ))
    {
        printf( "      no answer, error %lu\n", GetLastError() );
        return FALSE;
    }
    while (used < sizeof(text) - 1 && WinHttpReadData( request, text + used, sizeof(text) - 1 - used, &size ) && size)
        used += size;
    text[used] = 0;
    if (!strcmp( text, expected )) return TRUE;
    printf( "      sent \"%s\"\n      not  \"%s\"\n", text, expected );
    return FALSE;
}

struct async_state { HANDLE done; DWORD status, value; };

static void CALLBACK http_status( HINTERNET handle, DWORD_PTR context, DWORD status, void *info, DWORD size )
{
    struct async_state *state = (struct async_state *)context;

    (void)handle;
    if (!state) return;
    switch (status)
    {
        case WINHTTP_CALLBACK_STATUS_READ_COMPLETE:
            state->value = size;
            break;
        case WINHTTP_CALLBACK_STATUS_WRITE_COMPLETE:
            state->value = *(DWORD *)info;
            break;
        case WINHTTP_CALLBACK_STATUS_REQUEST_ERROR:
            state->value = ((WINHTTP_ASYNC_RESULT *)info)->dwError;
            break;
        case WINHTTP_CALLBACK_STATUS_SENDREQUEST_COMPLETE:
        case WINHTTP_CALLBACK_STATUS_HEADERS_AVAILABLE:
            break;
        default:
            return;
    }
    state->status = status;
    SetEvent( state->done );
}

static BOOL reached( struct async_state *state, DWORD status )
{
    if (WaitForSingleObject( state->done, 20000 )) return FALSE;
    if (state->status == status) return TRUE;
    printf( "      status %#lx, %lu\n", state->status, state->value );
    return FALSE;
}

/* The way Microsoft's XCurl works: every call returns at once. */
static void check_async( WORD port )
{
    struct async_state state = { CreateEventA( NULL, FALSE, FALSE, NULL ), 0, 0 };
    HINTERNET session, connect, request;
    char text[256] = "";
    BOOL ok;

    session = WinHttpOpen( L"bench", WINHTTP_ACCESS_TYPE_NO_PROXY, NULL, NULL, WINHTTP_FLAG_ASYNC );
    WinHttpSetStatusCallback( session, http_status, WINHTTP_CALLBACK_FLAG_ALL_NOTIFICATIONS, 0 );
    connect = WinHttpConnect( session, L"127.0.0.1", port, 0 );
    request = WinHttpOpenRequest( connect, L"POST", L"/echo", NULL, NULL, NULL, WINHTTP_FLAG_AUTOMATIC_CHUNKING );
    ok = WinHttpSendRequest( request, NULL, 0, NULL, 0, 0, (DWORD_PTR)&state ) &&
         reached( &state, WINHTTP_CALLBACK_STATUS_SENDREQUEST_COMPLETE ) &&
         WinHttpWriteData( request, "one,", 4, NULL ) &&
         reached( &state, WINHTTP_CALLBACK_STATUS_WRITE_COMPLETE ) && state.value == 4 &&
         WinHttpWriteData( request, "two", 3, NULL ) &&
         reached( &state, WINHTTP_CALLBACK_STATUS_WRITE_COMPLETE ) && state.value == 3 &&
         WinHttpReceiveResponse( request, NULL ) &&
         reached( &state, WINHTTP_CALLBACK_STATUS_HEADERS_AVAILABLE ) &&
         WinHttpReadData( request, text, sizeof(text) - 1, NULL ) &&
         reached( &state, WINHTTP_CALLBACK_STATUS_READ_COMPLETE );
    if (ok && strcmp( text, "POST /echo chunked [one,two]" ))
    {
        printf( "      sent \"%s\"\n", text );
        ok = FALSE;
    }
    check( "a body in chunks, in the background", ok, GetLastError() );
    WinHttpSetStatusCallback( session, NULL, WINHTTP_CALLBACK_FLAG_ALL_NOTIFICATIONS, 0 );
    WinHttpCloseHandle( request );
    WinHttpCloseHandle( connect );
    WinHttpCloseHandle( session );
}

static int check_http( WORD port )
{
    HINTERNET session = WinHttpOpen( L"bench", WINHTTP_ACCESS_TYPE_NO_PROXY, NULL, NULL, 0 ), request;
    DWORD all = 3, unknown = 0x80, on = 1;
    BOOL ok;

    connection = WinHttpConnect( session, L"127.0.0.1", port, 0 );

    /* What every title does. */
    request = open_request( L"POST", L"/echo", 0 );
    ok = WinHttpSendRequest( request, NULL, 0, (void *)"body", 4, 4, 0 ) && answered( request, "POST /echo length=4 [body]" );
    check( "a body of known length", ok, GetLastError() );
    WinHttpCloseHandle( request );
    request = open_request( L"POST", L"/echo", 0 );
    ok = WinHttpSendRequest( request, NULL, 0, NULL, 0, 0, 0 ) && answered( request, "POST /echo length=0 []" );
    check( "no body", ok, GetLastError() );
    WinHttpCloseHandle( request );
    request = open_request( L"POST", L"/echo", 0 );
    ok = WinHttpAddRequestHeaders( request, L"Transfer-Encoding: chunked", ~0u, WINHTTP_ADDREQ_FLAG_ADD ) &&
         WinHttpSendRequest( request, NULL, 0, NULL, 0, 0, 0 ) &&
         write_body( request, "4\r\nmine\r\n0\r\n\r\n" ) && answered( request, "POST /echo chunked [mine]" );
    check( "chunks the program writes itself", ok, GetLastError() );
    WinHttpCloseHandle( request );
    request = open_request( L"GET", L"/echo", 0 );
    ok = WinHttpSendRequest( request, NULL, 0, NULL, 0, 0, 0 ) && answered( request, "GET /echo []" );
    check( "a GET", ok, GetLastError() );
    WinHttpCloseHandle( request );

    /* What Microsoft's XCurl does. */
    request = open_request( L"GET", L"/echo", WINHTTP_FLAG_AUTOMATIC_CHUNKING );
    ok = WinHttpSendRequest( request, NULL, 0, NULL, 0, 0, 0 ) && answered( request, "GET /echo []" );
    check( "a GET with automatic chunks", ok, GetLastError() );
    WinHttpCloseHandle( request );
    request = open_request( L"POST", L"/echo", WINHTTP_FLAG_AUTOMATIC_CHUNKING );
    ok = WinHttpSendRequest( request, NULL, 0, NULL, 0, 0, 0 ) && write_body( request, "one," ) &&
         write_body( request, "two" ) && answered( request, "POST /echo chunked [one,two]" );
    check( "a body in chunks", ok, GetLastError() );
    WinHttpCloseHandle( request );
    request = open_request( L"POST", L"/echo", WINHTTP_FLAG_AUTOMATIC_CHUNKING );
    ok = WinHttpSendRequest( request, NULL, 0, NULL, 0, 0, 0 ) && write_body( request, "end" ) &&
         write_body( request, "" ) && answered( request, "POST /echo chunked [end]" );
    check( "an empty write ends the body", ok, GetLastError() );
    WinHttpCloseHandle( request );
    request = open_request( L"POST", L"/echo", WINHTTP_FLAG_AUTOMATIC_CHUNKING );
    ok = WinHttpSendRequest( request, NULL, 0, NULL, 0, 0, 0 ) && answered( request, "POST /echo chunked []" );
    check( "a body nobody writes", ok, GetLastError() );
    WinHttpCloseHandle( request );
    request = open_request( L"POST", L"/echo", WINHTTP_FLAG_AUTOMATIC_CHUNKING );
    ok = WinHttpSendRequest( request, NULL, 0, (void *)"body", 4, 4, 0 ) && answered( request, "POST /echo length=4 [body]" );
    check( "a known length wins over the flag", ok, GetLastError() );
    WinHttpCloseHandle( request );
    request = open_request( L"POST", L"/found", WINHTTP_FLAG_AUTOMATIC_CHUNKING );
    ok = WinHttpSendRequest( request, NULL, 0, NULL, 0, 0, 0 ) && write_body( request, "moved" ) &&
         answered( request, "GET /echo []" );
    check( "chunks, then a redirect to a GET", ok, GetLastError() );
    WinHttpCloseHandle( request );
    request = open_request( L"POST", L"/temporary", WINHTTP_FLAG_AUTOMATIC_CHUNKING );
    ok = WinHttpSendRequest( request, NULL, 0, NULL, 0, 0, 0 ) && write_body( request, "again" ) &&
         !WinHttpReceiveResponse( request, NULL ) && GetLastError() == ERROR_WINHTTP_RESEND_REQUEST;
    check( "chunks, then a redirect that wants them again", ok, GetLastError() );
    ok = ok && WinHttpSendRequest( request, NULL, 0, NULL, 0, 0, 0 ) && write_body( request, "again" ) &&
         answered( request, "POST /echo chunked [again]" );
    check( "and the program sends them again", ok, GetLastError() );
    WinHttpCloseHandle( request );
    check_async( port );

    request = open_request( L"GET", L"/encoding", 0 );
    ok = WinHttpSendRequest( request, L"Accept-Encoding: gzip", ~0u, NULL, 0, 0, 0 ) && answered( request, "gzip" );
    check( "compression the program asks for", ok, GetLastError() );
    WinHttpCloseHandle( request );
    request = open_request( L"GET", L"/encoding", 0 );
    ok = WinHttpSetOption( request, WINHTTP_OPTION_DECOMPRESSION, &all, sizeof(all) ) &&
         WinHttpSendRequest( request, NULL, 0, NULL, 0, 0, 0 ) && answered( request, "identity" );
    check( "compression WinHTTP is to undo", ok, GetLastError() );
    ok = !WinHttpSetOption( request, WINHTTP_OPTION_DECOMPRESSION, &unknown, sizeof(unknown) ) &&
         GetLastError() == ERROR_INVALID_PARAMETER;
    check( "a compression there is none of", ok, GetLastError() );
    WinHttpCloseHandle( request );
    ok = WinHttpSetOption( session, WINHTTP_OPTION_IPV6_FAST_FALLBACK, &on, sizeof(on) );
    check( "falling back from IPv6", ok, GetLastError() );

    WinHttpCloseHandle( connection );
    WinHttpCloseHandle( session );
    return wrong;
}

int main( int argc, char **argv )
{
    char value[8] = "";
    int result;

    if (argc != 3) return 2;
    GetEnvironmentVariableA( "WINEGDK_TITLE_SERVICES", value, sizeof(value) );
    title = !strcmp( value, "1" );
    if (!strcmp( argv[1], "http" )) result = check_http( atoi( argv[2] ) );
    else if (!start_runtime())
    {
        printf( "the runtime did not start\n" );
        result = 64;
    }
    else if (!strcmp( argv[1], "token" )) result = print_token( argv[2] );
    else result = check_runtime( !strcmp( argv[2], "again" ) );
    printf( "result %d\n", result );
    fflush( stdout );
    /* The queues' threads go with the process. */
    TerminateProcess( GetCurrentProcess(), result );
    return result;
}
