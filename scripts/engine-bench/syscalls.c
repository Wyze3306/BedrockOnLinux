/* syscalls.c — a program that calls the Windows kernel without ntdll.dll.
 *
 * Protected games do: they read the number of a system call from ntdll's code
 * and run the instruction themselves, from their own code and from pages they
 * allocate. This one goes through the same steps as Minecraft Dungeons II,
 * whose first such call is NtAllocateVirtualMemory: Linux takes its number for
 * sched_yield(), which succeeds and allocates nothing, and the game then reads
 * the page it did not get.
 *
 * Prints one line a step and "result N", a bit for each that failed. With an
 * argument it only tries the first step, which is harmless where the calls do
 * reach Linux: most of the other numbers are not.
 */
#include <windows.h>
#include <winternl.h>
#include <stdio.h>
#include <string.h>

typedef NTSTATUS (*direct_call)( ULONG_PTR, ULONG_PTR, ULONG_PTR, ULONG_PTR,
                                 ULONG_PTR, ULONG_PTR );

/* The number goes in the first argument's place; the rest moves down one, and
 * the stack keeps the layout a Windows system call expects. */
NTSTATUS direct( ULONG_PTR a1, ULONG_PTR a2, ULONG_PTR a3, ULONG_PTR a4,
                 ULONG_PTR a5, ULONG_PTR a6 );
extern DWORD direct_nr;
__asm__( ".data\n.globl direct_nr\ndirect_nr: .long 0\n.text\n"
         ".globl direct\ndirect:\n\t"
         "movq %rcx,%r10\n\t"
         "movl direct_nr(%rip),%eax\n\t"
         "syscall\n\t"
         "ret" );

/* As the game does it: the return address is swapped into r15, and the page it
 * allocated holds "syscall; xchg [rsp],r15; ret; nop". */
NTSTATUS through_page( ULONG_PTR a1, ULONG_PTR a2, ULONG_PTR a3, ULONG_PTR a4,
                       ULONG_PTR a5, ULONG_PTR a6 );
extern DWORD page_nr;
extern void *page;
__asm__( ".data\n.globl page_nr\npage_nr: .long 0\n"
         ".balign 8\n.globl page\npage: .quad 0\n.text\n"
         ".globl through_page\nthrough_page:\n\t"
         "movl page_nr(%rip),%eax\n\t"
         "movq %rcx,%r10\n\t"
         "xchgq %r15,(%rsp)\n\t"
         "jmpq *page(%rip)" );
static const BYTE page_code[8] = { 0x0f, 0x05, 0x4c, 0x87, 0x3c, 0x24, 0xc3, 0x90 };

/* Any number, for the threads: they cannot share the variables above. */
NTSTATUS numbered( ULONG_PTR a1, ULONG_PTR a2, ULONG_PTR a3, ULONG_PTR a4,
                   ULONG_PTR nr );
__asm__( ".globl numbered\nnumbered:\n\t"
         "movq %rcx,%r10\n\t"
         "movl 0x28(%rsp),%eax\n\t"
         "syscall\n\t"
         "ret" );

static DWORD number( const char *name )
{
    const BYTE *code = (const BYTE *)GetProcAddress( GetModuleHandleA( "ntdll.dll" ), name );

    if (code && code[0] == 0x4c && code[1] == 0x8b && code[2] == 0xd1 && code[3] == 0xb8)
        return *(const DWORD *)(code + 4);
    printf( "no number for %s\n", name );
    ExitProcess( 99 );
}

static int result;
static void step( int bit, const char *what, int ok )
{
    printf( "  %-58s %s\n", what, ok ? "ok" : "FAILED" );
    fflush( stdout );
    if (!ok) result |= 1 << bit;
}

static HANDLE event;
static DWORD nr_set, nr_wait, nr_query, nr_yield;
static LONG wrong;
static volatile LONG stop;

static DWORD WINAPI setter( void *arg )
{
    LONG previous = 0;
    Sleep( 200 );
    return numbered( (ULONG_PTR)event, (ULONG_PTR)&previous, 0, 0, nr_set );
}

static DWORD WINAPI worker( void *arg )
{
    HANDLE mine = CreateEventA( NULL, FALSE, FALSE, NULL );
    LARGE_INTEGER zero = { 0 };

    for (int i = 0; i < 4000; i++)
    {
        LONG previous = 7;
        if (numbered( (ULONG_PTR)mine, (ULONG_PTR)&previous, 0, 0, nr_set ) || previous)
            InterlockedIncrement( &wrong );
        if (numbered( (ULONG_PTR)mine, 0, (ULONG_PTR)&zero, 0, nr_wait ))
            InterlockedIncrement( &wrong );
        if (numbered( (ULONG_PTR)mine, 0, (ULONG_PTR)&zero, 0, nr_wait ) != 0x102)
            InterlockedIncrement( &wrong );
        if (!(i % 16)) Sleep( 0 );
        if (!(i % 256))
        {
            char *p = HeapAlloc( GetProcessHeap(), 0, 100000 + i );
            if (!p) InterlockedIncrement( &wrong );
            HeapFree( GetProcessHeap(), 0, p );
        }
    }
    CloseHandle( mine );
    return 0;
}

static DWORD WINAPI spinner( void *arg )
{
    ULONG size;
    while (!stop)
    {
        size = 0;
        if (numbered( 5, 0, 0, (ULONG_PTR)&size, nr_query ) != (NTSTATUS)0xc0000004 || !size)
            InterlockedIncrement( &wrong );
    }
    return 0;
}

static int handled;
static NTSTATUS in_handler;
static LONG CALLBACK handler( EXCEPTION_POINTERS *info )
{
    LONG previous = 0;

    if (info->ExceptionRecord->ExceptionCode != EXCEPTION_ACCESS_VIOLATION)
        return EXCEPTION_CONTINUE_SEARCH;
    handled++;
    in_handler = numbered( (ULONG_PTR)event, (ULONG_PTR)&previous, 0, 0, nr_set );
    info->ContextRecord->Rip += 3; /* the read below */
    return EXCEPTION_CONTINUE_EXECUTION;
}

int main( int argc, char **argv )
{
    void *base = NULL;
    SIZE_T size = 0x1000;
    ULONG length = 0;
    NTSTATUS status;
    HANDLE thread, threads[8];
    LARGE_INTEGER timeout, start, end, frequency;
    LONG previous;

    direct_nr = number( "NtAllocateVirtualMemory" );
    status = direct( (ULONG_PTR)GetCurrentProcess(), (ULONG_PTR)&base, 0, (ULONG_PTR)&size,
                     MEM_COMMIT | MEM_RESERVE, PAGE_EXECUTE_READWRITE );
    printf( "  NtAllocateVirtualMemory is %#lx here: status %#lx, address %p\n",
            direct_nr, (unsigned long)status, base );
    step( 0, "memory allocated by a direct call", !status && base );
    if (argc > 1 || !base) goto done;

    memcpy( base, page_code, sizeof(page_code) );
    page = base;
    page_nr = number( "NtQuerySystemInformation" );
    status = through_page( 5 /* SystemProcessInformation */, 0, 0, (ULONG_PTR)&length, 0, 0 );
    step( 1, "the game's own page: size of the process list",
          status == (NTSTATUS)0xc0000004 && length );

    nr_set = number( "NtSetEvent" );
    nr_wait = number( "NtWaitForSingleObject" );
    nr_query = page_nr;
    nr_yield = number( "NtYieldExecution" );
    event = CreateEventA( NULL, FALSE, FALSE, NULL );
    thread = CreateThread( NULL, 0, setter, NULL, 0, NULL );
    timeout.QuadPart = -50000000;
    status = numbered( (ULONG_PTR)event, 0, (ULONG_PTR)&timeout, 0, nr_wait );
    step( 2, "a wait another thread ends, both direct", !status );
    WaitForSingleObject( thread, INFINITE );

    /* A signal handler that returns to the program must leave the trap on. */
    AddVectoredExceptionHandler( TRUE, handler );
    __asm__ volatile( "xorq %%rax,%%rax\n\tmovq (%%rax),%%rax" ::: "rax", "memory" );
    status = numbered( (ULONG_PTR)event, 0, (ULONG_PTR)&timeout, 0, nr_wait );
    step( 3, "from an exception handler, and after it",
          handled == 1 && !in_handler && !status );

    {
        char *watched = VirtualAlloc( NULL, 0x10000, MEM_COMMIT | MEM_RESERVE | MEM_WRITE_WATCH,
                                      PAGE_READWRITE );
        int ok = watched != NULL;
        for (int i = 0; ok && i < 16; i++)
        {
            watched[i * 0x1000] = 1; /* Wine settles this fault in its handler */
            if (numbered( (ULONG_PTR)event, (ULONG_PTR)&previous, 0, 0, nr_set )) ok = 0;
        }
        step( 4, "after a page fault Wine settles by itself", ok );
    }

    wrong = 0;
    for (int i = 0; i < 8; i++) threads[i] = CreateThread( NULL, 0, worker, NULL, 0, NULL );
    WaitForMultipleObjects( 8, threads, TRUE, INFINITE );
    step( 5, "eight threads, 12000 direct calls each", !wrong );

    wrong = 0;
    thread = CreateThread( NULL, 0, spinner, NULL, 0, NULL );
    for (int i = 0; i < 300; i++)
    {
        CONTEXT context = { .ContextFlags = CONTEXT_FULL };
        SuspendThread( thread );
        if (!GetThreadContext( thread, &context ) || !SetThreadContext( thread, &context ))
            InterlockedIncrement( &wrong );
        ResumeThread( thread );
        if (!(i % 10)) Sleep( 1 );
    }
    stop = 1;
    WaitForSingleObject( thread, INFINITE );
    step( 6, "a thread stopped and read 300 times in them", !wrong );

    {
        /* The rest of Windows goes on as usual. */
        HMODULE module = LoadLibraryA( "bcrypt.dll" );
        LONG (WINAPI *random)( void *, BYTE *, ULONG, ULONG ) =
            (void *)GetProcAddress( module, "BCryptGenRandom" );
        BYTE bytes[32] = { 0 };
        char path[MAX_PATH], name[MAX_PATH];
        DWORD written = 0;
        HANDLE file;

        GetTempPathA( sizeof(path), path );
        GetTempFileNameA( path, "bol", 0, name );
        file = CreateFileA( name, GENERIC_WRITE, 0, NULL, CREATE_ALWAYS, 0, NULL );
        step( 7, "a library with a Unix half, a file",
              random && !random( NULL, bytes, sizeof(bytes), 2 ) && (bytes[0] | bytes[1] | bytes[2]) &&
              WriteFile( file, bytes, sizeof(bytes), &written, NULL ) && written == sizeof(bytes) );
        CloseHandle( file );
        DeleteFileA( name );
    }

    QueryPerformanceFrequency( &frequency );
    QueryPerformanceCounter( &start );
    for (int i = 0; i < 200000; i++) SetEvent( event );
    QueryPerformanceCounter( &end );
    printf( "  SetEvent through ntdll: %.0f ns\n",
            (end.QuadPart - start.QuadPart) * 1e9 / frequency.QuadPart / 200000 );
    QueryPerformanceCounter( &start );
    for (int i = 0; i < 200000; i++) numbered( (ULONG_PTR)event, (ULONG_PTR)&previous, 0, 0, nr_set );
    QueryPerformanceCounter( &end );
    printf( "  NtSetEvent called directly: %.0f ns\n",
            (end.QuadPart - start.QuadPart) * 1e9 / frequency.QuadPart / 200000 );

done:
    printf( "result %d\n", result );
    fflush( stdout );
    return result;
}
