/* shown.c — which frame of pace.exe an X server shows, and since when.
 *
 * shown X Y SECONDS > log       one "REALTIME_MS RED" line per change
 *
 * pace.exe paints each frame with its number in the red channel (modulo 256),
 * so one pixel of the screen, read a few thousand times a second, tells when
 * each frame came up. On a server without a compositor that is the picture a
 * player sees.
 */
#include <X11/Xlib.h>
#include <X11/Xutil.h>
#include <stdio.h>
#include <stdlib.h>
#include <time.h>
#include <unistd.h>

static double now_ms( void )
{
    struct timespec t;
    clock_gettime( CLOCK_REALTIME, &t );
    return t.tv_sec * 1e3 + t.tv_nsec / 1e6;
}

int main( int argc, char **argv )
{
    Display *display = XOpenDisplay( NULL );
    int x = argc > 1 ? atoi( argv[1] ) : 0, y = argc > 2 ? atoi( argv[2] ) : 0;
    double end = now_ms() + (argc > 3 ? atof( argv[3] ) : 10) * 1e3;
    long last = -1;

    if (!display) return 1;
    setvbuf( stdout, NULL, _IOLBF, 0 );
    while (now_ms() < end)
    {
        XImage *image = XGetImage( display, DefaultRootWindow( display ), x, y, 1, 1, AllPlanes, ZPixmap );
        long red;

        if (!image) return 1;
        red = (XGetPixel( image, 0, 0 ) >> 16) & 0xff;
        XDestroyImage( image );
        if (red != last) printf( "%.3f %ld\n", now_ms(), red );
        last = red;
        usleep( 200 );
    }
    return 0;
}
