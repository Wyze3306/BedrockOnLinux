/* Muffin as Cinnamon runs it, without the rest of Cinnamon, for keys.py.
 *
 * Fedora ships Muffin's library alone, and it is not Muffin that takes the key
 * that locates the pointer: Cinnamon does, by asking Muffin for a shortcut made
 * of that key (js/ui/locatePointer.js and addHotKeyArray in keybindings.js).
 * This asks for the same shortcut, from the same two settings. SIGUSR1 adds
 * one for Right Ctrl. */
#include <clutter/clutter.h>
#include <glib-unix.h>
#include <meta/display.h>
#include <meta/main.h>
#include <meta/meta-plugin.h>

typedef struct { MetaPlugin parent; } Plugin;
typedef struct { MetaPluginClass parent; } PluginClass;

GType plugin_get_type(void);
G_DEFINE_TYPE(Plugin, plugin, META_TYPE_PLUGIN)

static void located(MetaDisplay *display, MetaWindow *window,
                    ClutterKeyEvent *event, MetaKeyBinding *binding,
                    gpointer data)
{
    g_printerr("pointer located\n");
}

static gboolean take_right_ctrl(gpointer display)
{
    const char *keys[] = {"Control_R", NULL};

    meta_display_add_custom_keybinding(display, "locate-pointer-right", keys,
                                       located, NULL, NULL);
    return G_SOURCE_REMOVE;
}

static void start(MetaPlugin *plugin)
{
    MetaDisplay *display = meta_plugin_get_display(plugin);
    GSettings *mouse = g_settings_new("org.cinnamon.desktop.peripherals.mouse");
    GSettings *muffin = g_settings_new("org.cinnamon.muffin");

    if (g_settings_get_boolean(mouse, "locate-pointer")) {
        char **keys = g_settings_get_strv(muffin, "locate-pointer-key");
        guint action = meta_display_add_custom_keybinding(
            display, "locate-pointer", (const char **)keys, located, NULL, NULL);

        g_printerr("shortcut %s: %u\n", keys[0], action);
        g_strfreev(keys);
    }
    g_unix_signal_add(SIGUSR1, take_right_ctrl, display);
    clutter_actor_show(meta_get_stage_for_display(display));
}

static void plugin_class_init(PluginClass *class)
{
    META_PLUGIN_CLASS(class)->start = start;
}

static void plugin_init(Plugin *plugin)
{
}

int main(int argc, char **argv)
{
    GOptionContext *options = meta_get_option_context();
    GError *error = NULL;

    if (!g_option_context_parse(options, &argc, &argv, &error))
        g_error("%s", error->message);
    g_option_context_free(options);
    meta_plugin_manager_set_plugin_type(plugin_get_type());
    meta_init();
    meta_register_with_session();
    return meta_run();
}
