/* keys.exe — what a game is told of the keyboard.
 *
 * Opens a window and prints each key message it gets, and each press or
 * release that raw input reports, until it is closed:
 *
 *   msg down 11 ext 0 repeat 0 ctrl 1     the key, and GetKeyState(VK_CONTROL)
 *   raw down 11 ext 0
 *
 * The 2 key confines the pointer to the window, as a game does. keys.py
 * presses the keys and reads this.
 */
#include <stdio.h>
#include <windows.h>

static LRESULT CALLBACK window_proc(HWND window, UINT message, WPARAM wparam,
                                    LPARAM lparam)
{
    RAWINPUT input;
    UINT size = sizeof(input);

    switch (message)
    {
    case WM_KEYDOWN:
    case WM_SYSKEYDOWN:
    case WM_KEYUP:
    case WM_SYSKEYUP:
    {
        BOOL up = message == WM_KEYUP || message == WM_SYSKEYUP;
        printf("msg %s %02x ext %d repeat %d ctrl %d\n", up ? "up" : "down",
               (UINT)wparam, !!(HIWORD(lparam) & KF_EXTENDED),
               !up && (HIWORD(lparam) & KF_REPEAT),
               !!(GetKeyState(VK_CONTROL) & 0x8000));
        if (!up && wparam == '2')
        {
            RECT inside;
            GetClientRect(window, &inside);
            MapWindowPoints(window, NULL, (POINT *)&inside, 2);
            ClipCursor(&inside);
        }
        return 0;
    }
    case WM_INPUT:
        if (GetRawInputData((HRAWINPUT)lparam, RID_INPUT, &input, &size,
                            sizeof(RAWINPUTHEADER)) != (UINT)-1
            && input.header.dwType == RIM_TYPEKEYBOARD)
            printf("raw %s %02x ext %d\n",
                   input.data.keyboard.Flags & RI_KEY_BREAK ? "up" : "down",
                   input.data.keyboard.VKey,
                   !!(input.data.keyboard.Flags & RI_KEY_E0));
        break;
    case WM_SETFOCUS:
        printf("focus\n");
        break;
    case WM_DESTROY:
        PostQuitMessage(0);
        return 0;
    }
    return DefWindowProcW(window, message, wparam, lparam);
}

int main(void)
{
    WNDCLASSW class = {.lpfnWndProc = window_proc,
                       .hInstance = GetModuleHandleW(NULL),
                       .hbrBackground = (HBRUSH)(COLOR_WINDOW + 1),
                       .lpszClassName = L"keys"};
    RAWINPUTDEVICE keyboard = {.usUsagePage = 1, .usUsage = 6};
    HWND window;
    MSG message;

    setvbuf(stdout, NULL, _IONBF, 0);
    RegisterClassW(&class);
    window = CreateWindowW(L"keys", L"Keys", WS_OVERLAPPEDWINDOW | WS_VISIBLE,
                           100, 100, 640, 400, NULL, NULL, class.hInstance,
                           NULL);
    keyboard.hwndTarget = window;
    if (!window || !RegisterRawInputDevices(&keyboard, 1, sizeof(keyboard)))
        return 1;
    SetForegroundWindow(window);
    while (GetMessageW(&message, NULL, 0, 0) > 0) DispatchMessageW(&message);
    return 0;
}
