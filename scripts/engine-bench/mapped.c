/* mapped — starts itself again from an image that is ciphertext on disk.
 *
 * parent.exe and helper.exe are two copies of this program. Before the run
 * both files on disk are scrambled, as the Store keeps every executable of a
 * title, and WINE_DLL_FILE_MAP gives the plaintext of each. The parent, which
 * stands for the game, starts the helper three times, as the embedded browser
 * of Minecraft Dungeons starts UnrealCEFSubProcess.exe: by the path the map
 * was written with, by one in another case, and through a helper that starts
 * one of its own. A program that is in no map must start as ever.
 *
 * Before that it opens its own executable the way Minecraft Dungeons II does
 * (#537): it asks for the name of the file its image is mapped from, which is
 * a name in the kernel's namespace, and puts \\.\GLOBALROOT in front of it.
 * It must read its plaintext there. A file in no map, one that does not exist
 * and a device are asked for by the same way.
 *
 * Build: x86_64-w64-mingw32-gcc -O2 -municode mapped.c -o mapped.exe
 */
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <winternl.h>
#include <stdio.h>
#include <wchar.h>

static DWORD run( const WCHAR *path, const WCHAR *args )
{
    STARTUPINFOW startup = { sizeof(startup) };
    PROCESS_INFORMATION info;
    WCHAR cmdline[2 * MAX_PATH];
    DWORD code = ~0u;

    swprintf( cmdline, ARRAYSIZE(cmdline), L"\"%ls\" %ls", path, args );
    if (!CreateProcessW( path, cmdline, NULL, NULL, FALSE, 0, NULL, NULL, &startup, &info ))
    {
        printf( "cannot start %ls: error %lu\n", path, GetLastError() );
        fflush( stdout );
        return ~0u;
    }
    if (WaitForSingleObject( info.hProcess, 60000 )) TerminateProcess( info.hProcess, 99 );
    GetExitCodeProcess( info.hProcess, &code );
    CloseHandle( info.hProcess );
    CloseHandle( info.hThread );
    return code;
}

/* the name of the file mapped at an address, behind \\.\GLOBALROOT */
static BOOL root_name( void *address, WCHAR *path, size_t size )
{
    NTSTATUS (WINAPI *query)( HANDLE, void *, int, void *, SIZE_T, SIZE_T * );
    struct { UNICODE_STRING name; WCHAR buffer[2 * MAX_PATH]; } info;

    query = (void *)GetProcAddress( GetModuleHandleW( L"ntdll.dll" ), "NtQueryVirtualMemory" );
    if (query( GetCurrentProcess(), address, 2 /* MemoryMappedFilenameInformation */,
               &info, sizeof(info), NULL )) return FALSE;
    swprintf( path, size, L"\\\\.\\GLOBALROOT%.*ls",
              (int)(info.name.Length / sizeof(WCHAR)), info.name.Buffer );
    return TRUE;
}

static BOOL reads_mz( const WCHAR *path )
{
    HANDLE file = CreateFileW( path, GENERIC_READ, FILE_SHARE_READ, NULL, OPEN_EXISTING, 0, NULL );
    DWORD error = GetLastError(), count = 0;
    char start[2] = { 0 };

    if (file != INVALID_HANDLE_VALUE)
    {
        error = ReadFile( file, start, sizeof(start), &count, NULL ) ? 0 : GetLastError();
        CloseHandle( file );
    }
    if (count == 2 && start[0] == 'M' && start[1] == 'Z') return TRUE;
    printf( "cannot read %ls: error %lu, %02x %02x\n", path, error,
            (BYTE)start[0], (BYTE)start[1] );
    return FALSE;
}

static BOOL root_opens(void)
{
    WCHAR path[3 * MAX_PATH];
    HANDLE file;
    BOOL ok = TRUE;

    if (!root_name( GetModuleHandleW( NULL ), path, ARRAYSIZE(path) )) return FALSE;
    ok &= reads_mz( path );
    path[2] = '?';
    ok &= reads_mz( path );
    wcscat( path, L".missing" );
    file = CreateFileW( path, GENERIC_READ, FILE_SHARE_READ, NULL, OPEN_EXISTING, 0, NULL );
    if (file != INVALID_HANDLE_VALUE || GetLastError() != ERROR_FILE_NOT_FOUND)
    {
        printf( "%ls: %p, error %lu\n", path, file, GetLastError() );
        ok = FALSE;
    }
    if (!root_name( GetModuleHandleW( L"ntdll.dll" ), path, ARRAYSIZE(path) )) return FALSE;
    ok &= reads_mz( path );
    ok &= reads_mz( L"\\\\.\\GLOBALROOT\\??\\C:\\windows\\system32\\ntdll.dll" );
    ok &= reads_mz( L"\\\\?\\GlobalRoot\\??\\GLOBALROOT\\DosDevices\\C:\\windows\\system32\\ntdll.dll" );
    file = CreateFileW( L"\\\\.\\GLOBALROOT\\Device\\Null", GENERIC_READ, FILE_SHARE_READ | FILE_SHARE_WRITE,
                        NULL, OPEN_EXISTING, 0, NULL );
    if (file == INVALID_HANDLE_VALUE)
    {
        printf( "no Null device: error %lu\n", GetLastError() );
        ok = FALSE;
    }
    else CloseHandle( file );
    return ok;
}

int wmain( int argc, WCHAR **argv )
{
    WCHAR self[MAX_PATH], helper[MAX_PATH], shout[MAX_PATH], *name;
    const WCHAR *role = argc > 1 ? argv[1] : L"parent";
    int failed = 0;

    GetModuleFileNameW( NULL, self, ARRAYSIZE(self) );
    printf( "%ls: %ls\n", role, self );
    fflush( stdout );
    name = wcsrchr( self, '\\' ) + 1;
    wcscpy( helper, self );
    wcscpy( helper + (name - self), L"helper.exe" );

    if (!wcscmp( role, L"helper" )) return wcsicmp( name, L"helper.exe" ) ? 1 : 42;
    if (!wcscmp( role, L"nested" )) return run( helper, L"helper" ) == 42 ? 43 : 1;

    wcscpy( shout, helper );
    _wcsupr( shout + (name - self) );
    if (run( helper, L"helper" ) != 42) failed |= 1;
    if (run( shout, L"helper" ) != 42) failed |= 2;
    if (run( helper, L"nested" ) != 43) failed |= 4;
    if (run( L"C:\\windows\\system32\\cmd.exe", L"/c exit 7" ) != 7) failed |= 8;
    if (!root_opens()) failed |= 16;
    printf( "result %d\n", failed );
    fflush( stdout );
    return failed;
}
