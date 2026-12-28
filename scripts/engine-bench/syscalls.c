/* syscalls.c — a program that calls the Windows kernel without ntdll.dll.
 *
 * Protected games do: they read the number of a system call from ntdll's code
 * and run the instruction themselves, from their own code and from pages they
 * allocate. This one goes through the same steps as Minecraft Dungeons II,
 * whose first such call is NtAllocateVirtualMemory: Linux takes its number for
 * sched_yield(), which succeeds and allocates nothing, and the game then reads
 * the page it did not get.
 *
 * Prints one line a step and "result N", a bit for each that failed. Windows
 * itself passes every one. With "first" it only tries the first step, which is
 * harmless where the calls do reach Linux: most of the other numbers are not.
 * With "crash" it makes one or two calls and then stops on an instruction no
 * processor has, for the debugger the prefix names.
 */
#include <windows.h>
#include <winternl.h>
#include <stddef.h>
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
__asm__( ".text\n.globl numbered\nnumbered:\n\t"
         "movq %rcx,%r10\n\t"
         "movl 0x28(%rsp),%eax\n\t"
         "syscall\n\t"
         "ret" );

static DWORD number_in( const char *module, const char *name )
{
    const BYTE *code = (const BYTE *)GetProcAddress( LoadLibraryA( module ), name );

    if (code && code[0] == 0x4c && code[1] == 0x8b && code[2] == 0xd1 && code[3] == 0xb8)
        return *(const DWORD *)(code + 4);
    printf( "no number for %s\n", name );
    ExitProcess( 99 );
}

static DWORD number( const char *name )
{
    return number_in( "ntdll.dll", name );
}

/* What a program can see of a system call: all its registers, before and after.
 * "next" is the address after the instruction. */
struct registers
{
    ULONG64 rbx, rbp, rsi, rdi, r12, r13, r14, r15; /* 00 */
    ULONG64 rsp, flags, rcx, r11;                   /* 40 */
    ULONG64 rax, mxcsr, next, pad;                  /* 60 */
    ULONG64 xmm[16][2];                             /* 80 */
};
struct registers given __attribute__((used)), seen __attribute__((used));
/* The vector registers of "given", as xrstor takes them. When they are all
 * zero it is told so, and the processor knows it from then on, as it does
 * after a task switch: zeroes a program writes itself do not always count. */
BYTE given_vectors[576] __attribute__((used, aligned(64)));
extern void *ntdll_call;
__asm__( ".data\n.balign 8\n.globl ntdll_call\nntdll_call: .quad 0\n.text\n" );

#define EACH_XMM( f ) f(0) f(1) f(2) f(3) f(4) f(5) f(6) f(7) \
                      f(8) f(9) f(10) f(11) f(12) f(13) f(14) f(15)
#define KEPT_XMM( f ) f(6) f(7) f(8) f(9) f(10) f(11) f(12) f(13) f(14) f(15)
#define SAVE_XMM( n )    "movaps %xmm" #n ",(0x30+16*(" #n "-6))(%rsp)\n\t"
#define RESTORE_XMM( n ) "movaps (0x30+16*(" #n "-6))(%rsp),%xmm" #n "\n\t"
#define SEE_XMM( n )     "movups %xmm" #n ",seen+0x80+16*" #n "(%rip)\n\t"

#define OBSERVED( name, instruction ) \
    NTSTATUS name( ULONG_PTR a1, ULONG_PTR a2, ULONG_PTR a3, ULONG_PTR a4, ULONG_PTR nr ); \
    __asm__( ".text\n.globl " #name "\n" #name ":\n\t" \
             "pushq %rbx\n\tpushq %rbp\n\tpushq %rsi\n\tpushq %rdi\n\t" \
             "pushq %r12\n\tpushq %r13\n\tpushq %r14\n\tpushq %r15\n\t" \
             "subq $0xd8,%rsp\n\t" \
             KEPT_XMM( SAVE_XMM ) \
             "stmxcsr 0xd0(%rsp)\n\t" \
             "movq %rcx,%r10\n\t" \
             "movq %rdx,%r11\n\t" \
             "movl $2,%eax\n\t" \
             "xorl %edx,%edx\n\t" \
             "xrstor given_vectors(%rip)\n\t" \
             "movq %r11,%rdx\n\t" \
             "movl 0x140(%rsp),%eax\n\t" \
             "movq given(%rip),%rbx\n\t" \
             "movq given+0x08(%rip),%rbp\n\t" \
             "movq given+0x10(%rip),%rsi\n\t" \
             "movq given+0x18(%rip),%rdi\n\t" \
             "movq given+0x20(%rip),%r12\n\t" \
             "movq given+0x28(%rip),%r13\n\t" \
             "movq given+0x30(%rip),%r14\n\t" \
             "movq given+0x38(%rip),%r15\n\t" \
             "movq %rsp,given+0x40(%rip)\n\t" \
             "leaq 1f(%rip),%r11\n\t" \
             "movq %r11,given+0x70(%rip)\n\t" \
             "pushq given+0x48(%rip)\n\t" \
             "popfq\n\t" \
             instruction "\n" \
             "1:\tmovq %rcx,seen+0x50(%rip)\n\t" \
             "movq %r11,seen+0x58(%rip)\n\t" \
             "movq %rax,seen+0x60(%rip)\n\t" \
             "movq %rbx,seen(%rip)\n\t" \
             "movq %rbp,seen+0x08(%rip)\n\t" \
             "movq %rsi,seen+0x10(%rip)\n\t" \
             "movq %rdi,seen+0x18(%rip)\n\t" \
             "movq %r12,seen+0x20(%rip)\n\t" \
             "movq %r13,seen+0x28(%rip)\n\t" \
             "movq %r14,seen+0x30(%rip)\n\t" \
             "movq %r15,seen+0x38(%rip)\n\t" \
             "movq %rsp,seen+0x40(%rip)\n\t" \
             "pushfq\n\tpopq seen+0x48(%rip)\n\t" \
             "stmxcsr seen+0x68(%rip)\n\t" \
             EACH_XMM( SEE_XMM ) \
             "ldmxcsr 0xd0(%rsp)\n\t" \
             KEPT_XMM( RESTORE_XMM ) \
             "addq $0xd8,%rsp\n\t" \
             "popq %r15\n\tpopq %r14\n\tpopq %r13\n\tpopq %r12\n\t" \
             "popq %rdi\n\tpopq %rsi\n\tpopq %rbp\n\tpopq %rbx\n\t" \
             "ret" )

OBSERVED( by_syscall, "syscall" );
/* What ntdll does where the processor or the hypervisor asks for it: Windows
 * says so in KUSER_SHARED_DATA, and Wine says so too. */
OBSERVED( by_interrupt, "int $0x2e" );
OBSERVED( by_ntdll, "call *ntdll_call(%rip)" );

/* One system call under the trap flag, as a debugger or a protection does it. */
NTSTATUS single_step( ULONG_PTR a1, ULONG_PTR a2, ULONG_PTR a3, ULONG_PTR a4, ULONG_PTR nr );
extern const char stepped_first[], stepped_second[];
__asm__( ".text\n.globl single_step\nsingle_step:\n\t"
         "movq %rcx,%r10\n\t"
         "movl 0x28(%rsp),%eax\n\t"
         "pushfq\n\t"
         "orl $0x100,(%rsp)\n\t"
         "popfq\n\t"
         "syscall\n"
         ".globl stepped_first\nstepped_first:\n\t"
         "nop\n"
         ".globl stepped_second\nstepped_second:\n\t"
         "ret" );

/* A debug message Wine takes in its signal handler, then a call with nothing in
 * between: the handler itself must have left the trap on. */
NTSTATUS after_message( ULONG_PTR a1, ULONG_PTR a2, ULONG_PTR a3, ULONG_PTR a4, ULONG_PTR nr );
__asm__( ".text\n.globl after_message\nafter_message:\n\t"
         "movq %rcx,0x08(%rsp)\n\t"
         "movq %rdx,0x10(%rsp)\n\t"
         "leaq 1f(%rip),%rcx\n\t"
         "movl $1,%edx\n\t"
         "xorl %r8d,%r8d\n\t"
         "xorl %r9d,%r9d\n\t"
         "movl $1,%eax\n\t" /* BREAKPOINT_PRINT */
         "int $0x2d\n\t"
         "int3\n\t"
         "movq 0x08(%rsp),%r10\n\t"
         "movq 0x10(%rsp),%rdx\n\t"
         "movl 0x28(%rsp),%eax\n\t"
         "syscall\n\t"
         "ret\n"
         "1:\t.asciz \".\"" );

/* A call while %gs does not lead to the thread's own data: some protections
 * change it. "elsewhere" is where it leads. */
static BYTE nothing[0x2000];
void *elsewhere __attribute__((used));
NTSTATUS without_gs( ULONG_PTR a1, ULONG_PTR a2, ULONG_PTR a3, ULONG_PTR a4, ULONG_PTR nr );
__asm__( ".text\n.globl without_gs\nwithout_gs:\n\t"
         "movq %rbx,0x08(%rsp)\n\t"
         "movq %rcx,%r10\n\t"
         "movl 0x28(%rsp),%eax\n\t"
         "rdgsbase %rbx\n\t"
         "movq elsewhere(%rip),%rcx\n\t"
         "wrgsbase %rcx\n\t"
         "syscall\n\t"
         "wrgsbase %rbx\n\t"
         "movq 0x08(%rsp),%rbx\n\t"
         "ret" );

static int result;
static void step( int bit, const char *what, int ok )
{
    printf( "  %-58s %s\n", what, ok ? "ok" : "FAILED" );
    fflush( stdout );
    if (!ok) result |= 1 << bit;
}

static HANDLE event;
static DWORD nr_set, nr_wait, nr_query;
static LONG wrong, calls;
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
        InterlockedIncrement( &calls );
        for (int i = 0; i < 200000; i++) __asm__ volatile( "" );
    }
    return 0;
}

static int handled, refused, steps;
static ULONG64 stepped[4];
static NTSTATUS in_handler;
static LONG CALLBACK handler( EXCEPTION_POINTERS *info )
{
    LONG previous = 0;

    if (info->ExceptionRecord->ExceptionCode == EXCEPTION_SINGLE_STEP)
    {
        if (steps < 4) stepped[steps] = info->ContextRecord->Rip;
        if (!steps++) info->ContextRecord->EFlags |= 0x100;
        else info->ContextRecord->EFlags &= ~0x100;
        return EXCEPTION_CONTINUE_EXECUTION;
    }
    if (info->ExceptionRecord->ExceptionCode != EXCEPTION_ACCESS_VIOLATION)
        return EXCEPTION_CONTINUE_SEARCH;
    if (!memcmp( (void *)info->ContextRecord->Rip, "\xcd\x2e", 2 ))
    {
        refused++;
        info->ContextRecord->Rip += 2;
        return EXCEPTION_CONTINUE_EXECUTION;
    }
    if (memcmp( (void *)info->ContextRecord->Rip, "\x48\x8b\x00", 3 ) || info->ContextRecord->Rax)
        return EXCEPTION_CONTINUE_SEARCH;
    handled++;
    in_handler = numbered( (ULONG_PTR)event, (ULONG_PTR)&previous, 0, 0, nr_set );
    info->ContextRecord->Rip += 3; /* the read below */
    return EXCEPTION_CONTINUE_EXECUTION;
}

/* The registers a call must leave alone, and what the "syscall" instruction
 * itself does to two others: a program that made the call can read them all. */
enum { NTDLL, INTERRUPT, SYSCALL };
static int kept( const char *how, int by )
{
    int ok = 1;

    if (memcmp( &given, &seen, offsetof( struct registers, rsp ) ))
        ok = 0, printf( "    %s: a general register changed\n", how );
    if (given.rsp != seen.rsp) ok = 0, printf( "    %s: the stack moved\n", how );
    if (by != NTDLL && given.flags != seen.flags) /* the function has a test of its own */
        ok = 0, printf( "    %s: flags %#llx, now %#llx\n", how, given.flags, seen.flags );
    if (given.mxcsr != seen.mxcsr)
        ok = 0, printf( "    %s: MXCSR %#llx, now %#llx\n", how, given.mxcsr, seen.mxcsr );
    for (int i = 6; i < 16; i++)
        if (memcmp( given.xmm[i], seen.xmm[i], 16 ))
            ok = 0, printf( "    %s: xmm%d was %#llx, now %#llx\n",
                            how, i, given.xmm[i][0], seen.xmm[i][0] );
    if (by == SYSCALL && (seen.rcx != given.next || seen.r11 != given.flags))
        ok = 0, printf( "    %s: rcx %#llx for %#llx, r11 %#llx for %#llx\n",
                        how, seen.rcx, given.next, seen.r11, given.flags );
    return ok;
}

static void give( int vectors )
{
    ULONG64 *all = (ULONG64 *)&given;

    memset( &given, 0, sizeof(given) );
    memset( &seen, 0xcc, sizeof(seen) );
    seen.mxcsr = 0;
    for (int i = 0; i < 8; i++) all[i] = 0x1111111111111111ull * (i + 1);
    given.flags = 0xad7; /* carry, parity, adjust, zero, sign, overflow */
    given.mxcsr = vectors ? 0x7f80 /* round toward zero */ : 0x1f80;
    for (int i = 0; vectors && i < 16; i++)
    {
        given.xmm[i][0] = 0xa0a0a0a0a0a0a0a0ull + i;
        given.xmm[i][1] = 0xb0b0b0b0b0b0b0b0ull + i;
    }
    memset( given_vectors, 0, sizeof(given_vectors) );
    memcpy( given_vectors + 24, &given.mxcsr, sizeof(DWORD) );
    memcpy( given_vectors + 160, given.xmm, sizeof(given.xmm) );
    given_vectors[512] = vectors ? 2 : 0; /* what the area holds */
}

/* A processor saves vector registers that are all zero by saying so, without
 * writing the zeroes: whoever restores them has to know. */
static int zeroes( NTSTATUS (*call)( ULONG_PTR, ULONG_PTR, ULONG_PTR, ULONG_PTR, ULONG_PTR ),
                   const char *how, int by )
{
    LONG previous;

    give( 1 );
    call( (ULONG_PTR)event, (ULONG_PTR)&previous, 0, 0, nr_set );
    give( 0 );
    call( (ULONG_PTR)event, (ULONG_PTR)&previous, 0, 0, nr_set );
    return kept( how, by );
}

static LONG apc_calls;
static void CALLBACK apc( ULONG_PTR arg )
{
    LONG previous;
    if (!numbered( (ULONG_PTR)event, (ULONG_PTR)&previous, 0, 0, nr_set )) apc_calls++;
}

static volatile int passes;
static NTSTATUS resumed;
static __attribute__((noinline)) void resume( DWORD nr )
{
    static CONTEXT context;
    LONG previous;

    context.ContextFlags = CONTEXT_FULL;
    RtlCaptureContext( &context );
    if (!passes++) numbered( (ULONG_PTR)&context, FALSE, 0, 0, nr );
    resumed = numbered( (ULONG_PTR)event, (ULONG_PTR)&previous, 0, 0, nr_set );
}

static int callbacks;
static LRESULT CALLBACK window_proc( HWND window, UINT message, WPARAM wp, LPARAM lp )
{
    LONG previous;

    if ((message == WM_NCCREATE || message == WM_DESTROY) &&
        !numbered( (ULONG_PTR)event, (ULONG_PTR)&previous, 0, 0, nr_set ))
        callbacks++;
    return DefWindowProcA( window, message, wp, lp );
}

/* NtCreateFile takes eleven arguments, NtWriteFile nine, NtMapViewOfSection ten:
 * the kernel reads those past the fourth from the caller's stack. */
typedef NTSTATUS (*long_call)( ULONG_PTR, ULONG_PTR, ULONG_PTR, ULONG_PTR, ULONG_PTR, ULONG_PTR,
                               ULONG_PTR, ULONG_PTR, ULONG_PTR, ULONG_PTR, ULONG_PTR );

static int file_written( const char *name )
{
    const long_call call = (long_call)direct;
    static const char text[] = "written without ntdll";
    WCHAR path[MAX_PATH + 4] = L"\\??\\";
    char back[sizeof(text)] = "";
    UNICODE_STRING string = { 0 };
    OBJECT_ATTRIBUTES attributes;
    IO_STATUS_BLOCK io;
    HANDLE file = NULL;
    DWORD count = 0;
    NTSTATUS status;

    MultiByteToWideChar( CP_ACP, 0, name, -1, path + 4, MAX_PATH );
    string.Buffer = path;
    string.Length = lstrlenW( path ) * sizeof(WCHAR);
    string.MaximumLength = string.Length + sizeof(WCHAR);
    InitializeObjectAttributes( &attributes, &string, OBJ_CASE_INSENSITIVE, NULL, NULL );
    direct_nr = number( "NtCreateFile" );
    status = call( (ULONG_PTR)&file, GENERIC_WRITE | SYNCHRONIZE, (ULONG_PTR)&attributes,
                   (ULONG_PTR)&io, 0, FILE_ATTRIBUTE_NORMAL, 0, 5 /* FILE_OVERWRITE_IF */,
                   0x20 /* FILE_SYNCHRONOUS_IO_NONALERT */, 0, 0 );
    if (status) return printf( "    NtCreateFile: %#lx\n", (unsigned long)status ), 0;
    direct_nr = number( "NtWriteFile" );
    status = call( (ULONG_PTR)file, 0, 0, 0, (ULONG_PTR)&io, (ULONG_PTR)text, sizeof(text), 0, 0,
                   0, 0 );
    CloseHandle( file );
    file = CreateFileA( name, GENERIC_READ, 0, NULL, OPEN_EXISTING, 0, NULL );
    if (!ReadFile( file, back, sizeof(back), &count, NULL )) count = 0;
    CloseHandle( file );
    return !status && count == sizeof(text) && !memcmp( back, text, sizeof(text) );
}

static int section_mapped( void )
{
    const long_call call = (long_call)direct;
    HANDLE section = CreateFileMappingA( INVALID_HANDLE_VALUE, NULL, PAGE_READWRITE, 0, 0x3000, NULL );
    char *first = NULL, *second = MapViewOfFile( section, FILE_MAP_WRITE, 0, 0, 0 );
    SIZE_T size = 0;
    NTSTATUS status;
    int ok;

    direct_nr = number( "NtMapViewOfSection" );
    status = call( (ULONG_PTR)section, (ULONG_PTR)GetCurrentProcess(), (ULONG_PTR)&first, 0, 0, 0,
                   (ULONG_PTR)&size, 2 /* ViewUnmap */, 0, PAGE_READWRITE, 0 );
    ok = !status && first && size == 0x3000;
    if (ok) first[0x2fff] = 77, ok = second[0x2fff] == 77;
    direct_nr = number( "NtUnmapViewOfSection" );
    if (first) ok &= !call( (ULONG_PTR)GetCurrentProcess(), (ULONG_PTR)first, 0, 0, 0, 0, 0, 0, 0, 0, 0 );
    UnmapViewOfFile( second );
    CloseHandle( section );
    return ok;
}

int main( int argc, char **argv )
{
    const int first_only = argc > 1 && !strcmp( argv[1], "first" );
    const int crash = argc > 1 && !strcmp( argv[1], "crash" );
    void *base = NULL;
    SIZE_T size = 0x1000;
    ULONG length = 0;
    NTSTATUS status;
    HANDLE thread, threads[8];
    ULONGLONG since;
    DWORD ended;
    int outside = 0;
    LARGE_INTEGER timeout, start, end, frequency;
    LONG previous = 7;

    direct_nr = number( "NtAllocateVirtualMemory" );
    status = direct( (ULONG_PTR)GetCurrentProcess(), (ULONG_PTR)&base, 0, (ULONG_PTR)&size,
                     MEM_COMMIT | MEM_RESERVE, PAGE_EXECUTE_READWRITE );
    printf( "  NtAllocateVirtualMemory is %#lx here: status %#lx, address %p\n",
            direct_nr, (unsigned long)status, base );
    step( 0, "memory allocated by a direct call", !status && base );
    if (crash && !base) __builtin_trap();

    /* Neither depends on where the processor sends a "syscall". */
    AddVectoredExceptionHandler( TRUE, handler );
    event = CreateEventA( NULL, FALSE, FALSE, NULL );
    nr_set = number( "NtSetEvent" );
    give( 1 );
    status = by_interrupt( (ULONG_PTR)event, (ULONG_PTR)&previous, 0, 0, nr_set );
    step( 8, "a call through interrupt 0x2e",
          !refused && !status && !previous && !WaitForSingleObject( event, 0 ) );
    ntdll_call = GetProcAddress( GetModuleHandleA( "ntdll.dll" ), "NtSetEvent" );
    step( 11, "empty vector registers stay empty, through ntdll", zeroes( by_ntdll, "ntdll", NTDLL ) );
    if (first_only || !base) goto done;

    memcpy( base, page_code, sizeof(page_code) );
    page = base;
    page_nr = number( "NtQuerySystemInformation" );
    status = through_page( 5 /* SystemProcessInformation */, 0, 0, (ULONG_PTR)&length, 0, 0 );
    step( 1, "the game's own page: size of the process list",
          status == (NTSTATUS)0xc0000004 && length );
    if (crash) __builtin_trap();

    nr_wait = number( "NtWaitForSingleObject" );
    nr_query = page_nr;
    ResetEvent( event );
    since = GetTickCount64();
    thread = CreateThread( NULL, 0, setter, NULL, 0, NULL );
    timeout.QuadPart = -50000000;
    status = numbered( (ULONG_PTR)event, 0, (ULONG_PTR)&timeout, 0, nr_wait );
    since = GetTickCount64() - since;
    WaitForSingleObject( thread, INFINITE );
    step( 2, "a wait another thread ends, both direct",
          !status && since >= 100 && GetExitCodeThread( thread, &ended ) && !ended );

    /* A signal handler that returns to the program must leave the trap on. */
    __asm__ volatile( "xorq %%rax,%%rax\n\tmovq (%%rax),%%rax" ::: "rax", "memory" );
    ResetEvent( event );
    in_handler |= numbered( (ULONG_PTR)event, (ULONG_PTR)&previous, 0, 0, nr_set );
    status = numbered( (ULONG_PTR)event, 0, (ULONG_PTR)&timeout, 0, nr_wait );
    step( 3, "from an exception handler, and after it",
          handled == 1 && !in_handler && !status );

    {
        char *watched = VirtualAlloc( NULL, 0x10000, MEM_COMMIT | MEM_RESERVE | MEM_WRITE_WATCH,
                                      PAGE_READWRITE );
        int ok = watched != NULL;
        for (int i = 0; ok && i < 16; i++)
        {
            watched[i * 0x1000] = 1; /* a fault for Wine's handler, or for Linux since 6.7 */
            if (numbered( (ULONG_PTR)event, (ULONG_PTR)&previous, 0, 0, nr_set )) ok = 0;
        }
        for (int i = 0; i < 16; i++)
            if (after_message( (ULONG_PTR)event, (ULONG_PTR)&previous, 0, 0, nr_set )) ok = 0;
        step( 4, "after a signal Wine settles by itself", ok );
    }

    wrong = 0;
    for (int i = 0; i < 8; i++) threads[i] = CreateThread( NULL, 0, worker, NULL, 0, NULL );
    WaitForMultipleObjects( 8, threads, TRUE, INFINITE );
    for (int i = 0; i < 8; i++)
        if (!GetExitCodeThread( threads[i], &ended ) || ended) wrong++;
    step( 5, "eight threads, 12000 direct calls each", !wrong );

    wrong = 0;
    thread = CreateThread( NULL, 0, spinner, NULL, 0, NULL );
    for (int i = 0; i < 300; i++)
    {
        CONTEXT context = { .ContextFlags = CONTEXT_FULL };
        SuspendThread( thread );
        if (!GetThreadContext( thread, &context ) || !SetThreadContext( thread, &context ))
            InterlockedIncrement( &wrong );
        if (context.Rip >= (ULONG64)spinner && context.Rip < (ULONG64)spinner + 0x200)
            outside++;
        ResumeThread( thread );
        if (!(i % 10)) Sleep( 1 );
    }
    stop = 1;
    WaitForSingleObject( thread, INFINITE );
    step( 6, "a thread stopped 300 times, in them and between them",
          !wrong && calls && outside && outside < 300 );
    if (result & (1 << 6))
        printf( "    %ld wrong of %ld calls, stopped %d times between two\n", wrong, calls, outside );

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
        step( 12, "calls with nine to eleven arguments: a file, a mapping",
              file_written( name ) & section_mapped() );
        DeleteFileA( name );
    }

    {
        /* Wine asks Linux for this time and leaves through a door of its own. */
        void (WINAPI *precise)( FILETIME * ) = (void *)GetProcAddress(
            GetModuleHandleA( "kernel32.dll" ), "GetSystemTimePreciseAsFileTime" );
        FILETIME time;
        int ok = precise != NULL;

        for (int i = 0; ok && i < 1000; i++)
        {
            precise( &time );
            if (numbered( (ULONG_PTR)event, (ULONG_PTR)&previous, 0, 0, nr_set )) ok = 0;
        }
        step( 17, "right after a call to a Unix half", ok );
    }
    if (IsProcessorFeaturePresent( 22 /* PF_RDWRFSGSBASE_AVAILABLE */ ))
    {
        status = without_gs( (ULONG_PTR)event, (ULONG_PTR)&previous, 0, 0, nr_set );
        elsewhere = nothing;
        status |= without_gs( (ULONG_PTR)event, (ULONG_PTR)&previous, 0, 0, nr_set );
        step( 18, "while %gs leads nowhere, or to other data", !status );
    }

    give( 1 );
    by_syscall( (ULONG_PTR)event, (ULONG_PTR)&previous, 0, 0, nr_set );
    {
        int ok = kept( "syscall", SYSCALL );
        give( 1 );
        by_interrupt( (ULONG_PTR)event, (ULONG_PTR)&previous, 0, 0, nr_set );
        step( 9, "registers, flags and rounding kept", ok & kept( "interrupt 0x2e", INTERRUPT ) );
    }
    step( 10, "empty vector registers stay empty",
          zeroes( by_syscall, "syscall", SYSCALL ) &
              zeroes( by_interrupt, "interrupt 0x2e", INTERRUPT ) );

    step( 13, "numbers Windows does not have are refused",
          numbered( 0, 0, 0, 0, 0xfff ) == (NTSTATUS)0xc000001c &&
          numbered( 0, 0, 0, 0, 0x1fff ) == (NTSTATUS)0xc000001c );

    status = single_step( (ULONG_PTR)event, (ULONG_PTR)&previous, 0, 0, nr_set );
    step( 14, "a debugger's single step over a call",
          !status && steps == 2 && stepped[0] == (ULONG64)stepped_first &&
          stepped[1] == (ULONG64)stepped_second );
    if (result & (1 << 14))
        printf( "    %d steps, at %#llx and %#llx for %p and %p\n", steps, stepped[0], stepped[1],
                stepped_first, stepped_second );

    /* The other ways back into a program: each must leave the trap on. */
    QueueUserAPC( apc, GetCurrentThread(), 0 );
    status = numbered( TRUE, (ULONG_PTR)&timeout, 0, 0, number( "NtDelayExecution" ) );
    resume( number( "NtContinue" ) );
    step( 15, "an asynchronous call during a wait, a resumed context",
          status == 0xc0 && apc_calls == 1 && passes == 2 && !resumed &&
          !numbered( (ULONG_PTR)event, 0, (ULONG_PTR)&timeout, 0, nr_wait ) );

    {
        WNDCLASSA class = { .lpfnWndProc = window_proc, .lpszClassName = "bol" };
        HWND window;

        RegisterClassA( &class );
        window = CreateWindowA( "bol", "", 0, 0, 0, 0, 0, HWND_MESSAGE, NULL, NULL, NULL );
        step( 16, "a window called back, and closed by a direct call",
              window && callbacks == 1 &&
              numbered( (ULONG_PTR)window, 0, 0, 0,
                        number_in( "win32u.dll", "NtUserDestroyWindow" ) ) == TRUE &&
              callbacks == 2 && !IsWindow( window ) );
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
