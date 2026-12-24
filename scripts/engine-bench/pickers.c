/* pickers.c — choose a file the way Minecraft's first GDK builds do.
 *
 * Activates Windows.Storage.Pickers.FileOpenPicker, hands it a window, fills
 * its FileTypeFilter and reads the path of the StorageFile it completes with
 * (#556). A second thread answers the dialogs in the user's place.
 *
 * pickers.exe FOLDER, where FOLDER holds one.png and two.png. Prints one line
 * a step and "result N", a bit for each that failed.
 */
#include <windows.h>
#include <roapi.h>
#include <winstring.h>
#include <commdlg.h>
#include <dlgs.h>
#include <stdio.h>
#include <wchar.h>

/* The interfaces are called by their slot: the point is to check the layout
 * the game was compiled against, not the one of a header of ours. */
#define SLOT( object, slot, ... ) \
    (((HRESULT (WINAPI *)( void *, ##__VA_ARGS__ ))(*(void ***)(object))[slot]))
#define RELEASE( object ) ((ULONG (WINAPI *)( void * ))(*(void ***)(object))[2])( object )

static const GUID iid_picker =
    {0x2ca8278a, 0x12c5, 0x4c5f, {0x89, 0x77, 0x94, 0x54, 0x77, 0x93, 0xc2, 0x41}};
static const GUID iid_window =
    {0x3e68d4bd, 0x7135, 0x4d10, {0x80, 0x18, 0x9f, 0xb6, 0xd9, 0xf3, 0x3f, 0xa1}};
static const GUID iid_item =
    {0x4207a996, 0xca2f, 0x42f7, {0xbd, 0xe8, 0x8b, 0x10, 0x45, 0x7a, 0x7f, 0x30}};

static int result;
static void step( int bit, const char *what, int ok, HRESULT hr )
{
    printf( "  %-52s %s (%#lx)\n", what, ok ? "ok" : "FAILED", (unsigned long)hr );
    fflush( stdout );
    if (!ok) result |= 1 << bit;
}

static const WCHAR *folder; /* what to open first, or NULL */
static const WCHAR *answer; /* what to type, or NULL to dismiss the dialog */
static WCHAR shown_filter[256];

static BOOL CALLBACK find_edit( HWND window, LPARAM param )
{
    WCHAR name[32];
    GetClassNameW( window, name, 32 );
    if (_wcsicmp( name, L"Edit" ) || !IsWindowVisible( window )) return TRUE;
    *(HWND *)param = window;
    return FALSE;
}

static BOOL CALLBACK find_filter( HWND window, LPARAM param )
{
    if (GetDlgCtrlID( window ) != cmb1) return TRUE;
    SendMessageW( window, CB_GETLBTEXT, 0, param );
    return FALSE;
}

static BOOL CALLBACK find_dialog( HWND window, LPARAM param )
{
    WCHAR name[32];
    DWORD process;
    GetWindowThreadProcessId( window, &process );
    GetClassNameW( window, name, 32 );
    if (process != GetCurrentProcessId() || wcscmp( name, L"#32770" ) || !IsWindowVisible( window ))
        return TRUE;
    *(HWND *)param = window;
    return FALSE;
}

static DWORD WINAPI user( void *arg )
{
    HWND dialog = NULL, edit = NULL;

    for (int i = 0; i < 200 && !edit; i++)
    {
        Sleep( 100 );
        dialog = NULL;
        EnumWindows( find_dialog, (LPARAM)&dialog );
        if (dialog) EnumChildWindows( dialog, find_edit, (LPARAM)&edit );
    }
    if (!edit) return 1;
    Sleep( 300 );
    EnumChildWindows( dialog, find_filter, (LPARAM)shown_filter );
    if (folder)
    {
        SendMessageW( edit, WM_SETTEXT, 0, (LPARAM)folder );
        SendMessageW( dialog, WM_COMMAND, IDOK, 0 );
        Sleep( 300 );
    }
    if (answer) SendMessageW( edit, WM_SETTEXT, 0, (LPARAM)answer );
    PostMessageW( dialog, WM_COMMAND, answer ? IDOK : IDCANCEL, 0 );
    /* A refused name leaves it open: the check fails then, and goes on. */
    for (int i = 0; i < 100 && IsWindow( dialog ); i++) Sleep( 100 );
    if (IsWindow( dialog )) PostMessageW( dialog, WM_COMMAND, IDCANCEL, 0 );
    return 0;
}

static HSTRING string( const WCHAR *value )
{
    HSTRING out = NULL;
    WindowsCreateString( value, wcslen( value ), &out );
    return out;
}

static int same_path( void *file, const WCHAR *expected )
{
    void *item = NULL;
    HSTRING path = NULL;
    const WCHAR *value;
    int same = 0;

    if (FAILED(SLOT( file, 0, const GUID *, void ** )( file, &iid_item, &item ))) return 0;
    if (SUCCEEDED(SLOT( item, 12, HSTRING * )( item, &path )))
    {
        value = WindowsGetStringRawBuffer( path, NULL );
        same = !_wcsicmp( value, expected );
        if (!same) printf( "  got %ls instead of %ls\n", value, expected );
        WindowsDeleteString( path );
    }
    RELEASE( item );
    return same;
}

static LRESULT CALLBACK window_proc( HWND window, UINT message, WPARAM wparam, LPARAM lparam )
{
    return DefWindowProcW( window, message, wparam, lparam );
}

int wmain( int argc, WCHAR **argv )
{
    WNDCLASSW class = { .lpfnWndProc = window_proc, .lpszClassName = L"bench" };
    WCHAR one[MAX_PATH], two[MAX_PATH];
    void *instance = NULL, *picker = NULL, *window = NULL, *filter = NULL;
    void *operation = NULL, *file = NULL, *files = NULL;
    UINT32 count;
    HANDLE thread;
    HSTRING name;
    HRESULT hr;
    HWND owner;

    if (argc < 2) return 99;
    swprintf( one, MAX_PATH, L"%ls\\one.png", argv[1] );
    swprintf( two, MAX_PATH, L"%ls\\two.png", argv[1] );
    RegisterClassW( &class );
    owner = CreateWindowW( L"bench", L"bench", WS_OVERLAPPEDWINDOW | WS_VISIBLE, 0, 0, 800, 600,
                           NULL, NULL, NULL, NULL );
    if (!owner)
    {
        printf( "  no window, so no dialog either (%lu)\nresult 98\n", GetLastError() );
        return 98;
    }

    RoInitialize( RO_INIT_SINGLETHREADED );
    name = string( L"Windows.Storage.Pickers.FileOpenPicker" );
    hr = RoActivateInstance( name, (IInspectable **)&instance );
    if (SUCCEEDED(hr)) hr = SLOT( instance, 0, const GUID *, void ** )( instance, &iid_picker, &picker );
    step( 0, "the class answers", hr == S_OK && picker, hr );
    if (!picker) goto done;

    hr = SLOT( picker, 0, const GUID *, void ** )( picker, &iid_window, &window );
    if (SUCCEEDED(hr)) hr = SLOT( window, 3, HWND )( window, owner );
    step( 1, "it takes its owner window", hr == S_OK, hr );
    if (window) RELEASE( window );

    hr = SLOT( picker, 14, void ** )( picker, &filter );
    if (SUCCEEDED(hr)) hr = SLOT( filter, 13, HSTRING )( filter, string( L".png" ) );
    if (SUCCEEDED(hr)) hr = SLOT( filter, 13, HSTRING )( filter, string( L".jpg" ) );
    step( 2, "and the extensions to show", hr == S_OK, hr );

    answer = one;
    thread = CreateThread( NULL, 0, user, NULL, 0, NULL );
    hr = SLOT( picker, 15, void ** )( picker, &operation );
    WaitForSingleObject( thread, INFINITE );
    if (SUCCEEDED(hr)) hr = SLOT( operation, 8, void ** )( operation, &file );
    printf( "  shown: %ls\n", shown_filter );
    step( 3, "one file picked", hr == S_OK && file && same_path( file, one ), hr );
    if (file) RELEASE( file );
    if (operation) RELEASE( operation );

    answer = NULL;
    operation = file = NULL;
    thread = CreateThread( NULL, 0, user, NULL, 0, NULL );
    hr = SLOT( picker, 15, void ** )( picker, &operation );
    WaitForSingleObject( thread, INFINITE );
    if (SUCCEEDED(hr)) hr = SLOT( operation, 8, void ** )( operation, &file );
    step( 4, "a dismissed dialog gives none", hr == S_OK && !file, hr );
    if (operation) RELEASE( operation );

    folder = argv[1];
    answer = L"\"one.png\" \"two.png\"";
    operation = NULL;
    thread = CreateThread( NULL, 0, user, NULL, 0, NULL );
    hr = SLOT( picker, 16, void ** )( picker, &operation );
    WaitForSingleObject( thread, INFINITE );
    if (SUCCEEDED(hr)) hr = SLOT( operation, 8, void ** )( operation, &files );
    count = 0;
    if (files) SLOT( files, 7, UINT32 * )( files, &count );
    file = NULL;
    if (count == 2) SLOT( files, 6, UINT32, void ** )( files, 1, &file );
    step( 5, "two files picked", hr == S_OK && count == 2 && file &&
          (same_path( file, two ) || same_path( file, one )), hr );
    if (file) RELEASE( file );
    if (files) RELEASE( files );
    if (operation) RELEASE( operation );

    folder = answer = NULL;
    operation = files = NULL;
    count = 99;
    thread = CreateThread( NULL, 0, user, NULL, 0, NULL );
    hr = SLOT( picker, 16, void ** )( picker, &operation );
    WaitForSingleObject( thread, INFINITE );
    if (SUCCEEDED(hr)) hr = SLOT( operation, 8, void ** )( operation, &files );
    if (files) SLOT( files, 7, UINT32 * )( files, &count );
    step( 6, "a dismissed dialog gives an empty list", hr == S_OK && files && !count, hr );
    if (files) RELEASE( files );
    if (operation) RELEASE( operation );
    RELEASE( filter );
    RELEASE( picker );
    RELEASE( instance );

done:
    printf( "result %d\n", result );
    fflush( stdout );
    return result;
}
