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
 * Build: x86_64-w64-mingw32-gcc -O2 -municode mapped.c -o mapped.exe
 */
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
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
    printf( "result %d\n", failed );
    fflush( stdout );
    return failed;
}
