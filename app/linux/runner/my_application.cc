#include "my_application.h"
#include "terminal.h"

#include <flutter_linux/flutter_linux.h>
#include <cstring>

#include "flutter/generated_plugin_registrant.h"

struct _MyApplication {
  GtkApplication parent_instance;
  char** dart_entrypoint_arguments;
};

G_DEFINE_TYPE(MyApplication, my_application, GTK_TYPE_APPLICATION)

static gchar* window_state_path() {
  return g_build_filename(g_get_user_config_dir(), "slon", "window.ini", nullptr);
}

static gboolean save_window_state(GtkWidget* widget, GdkEvent*, gpointer) {
  auto* window = GTK_WINDOW(widget);
  GdkWindow* surface = gtk_widget_get_window(widget);
  if (!surface) return FALSE;
  const GdkWindowState state = gdk_window_get_state(surface);
  gint width = 1280, height = 720;
  gtk_window_get_size(window, &width, &height);
  g_autoptr(GKeyFile) file = g_key_file_new();
  g_key_file_set_integer(file, "window", "width", width);
  g_key_file_set_integer(file, "window", "height", height);
  g_key_file_set_boolean(file, "window", "maximized", state & GDK_WINDOW_STATE_MAXIMIZED);
  g_key_file_set_boolean(file, "window", "fullscreen", state & GDK_WINDOW_STATE_FULLSCREEN);
  g_autofree gchar* path = window_state_path();
  g_autofree gchar* directory = g_path_get_dirname(path);
  g_mkdir_with_parents(directory, 0700);
  g_autofree gchar* data = g_key_file_to_data(file, nullptr, nullptr);
  g_file_set_contents(path, data, -1, nullptr);
  return FALSE;
}

// Called when first Flutter frame received.
static void first_frame_cb(MyApplication* self, FlView* view) {
  gtk_widget_show(gtk_widget_get_toplevel(GTK_WIDGET(view)));
}

static void files_dropped(GtkWidget* view, GdkDragContext* context, gint x, gint y,
                          GtkSelectionData* selection, guint, guint time, gpointer) {
  g_auto(GStrv) uris = gtk_selection_data_get_uris(selection);
  g_autoptr(FlValue) paths = fl_value_new_list();
  guint count = 0;
  if (uris) for (gchar** uri = uris; *uri && count < 100; ++uri) {
    g_autofree gchar* host = nullptr;
    g_autoptr(GError) error = nullptr;
    g_autofree gchar* filename = g_filename_from_uri(*uri, &host, &error);
    if (!filename || (host && *host && !g_str_equal(host, "localhost")) ||
        !g_file_test(filename, G_FILE_TEST_EXISTS)) continue;
    g_autofree gchar* utf8 = g_filename_to_utf8(filename, -1, nullptr, nullptr, nullptr);
    if (!utf8 || strlen(utf8) > 16384) continue;
    fl_value_append_take(paths, fl_value_new_string(utf8));
    ++count;
  }
  if (count) {
    g_autoptr(FlValue) args = fl_value_new_map();
    fl_value_set_string_take(args, "x", fl_value_new_int(x));
    fl_value_set_string_take(args, "y", fl_value_new_int(y));
    fl_value_set_string(args, "paths", paths);
    auto* channel = FL_METHOD_CHANNEL(g_object_get_data(G_OBJECT(view), "slon-desktop-channel"));
    fl_method_channel_invoke_method(channel, "dropFiles", args, nullptr, nullptr, nullptr);
  }
  gtk_drag_finish(context, count > 0, FALSE, time);
}

static void desktop_method(FlMethodChannel*, FlMethodCall* call, gpointer data) {
  GtkWindow* window = GTK_WINDOW(data);
  const gchar* method = fl_method_call_get_name(call);
  g_autoptr(FlValue) result = nullptr;
  if (terminal_method(window, call, &result)) {
    fl_method_call_respond_success(call, result, nullptr);
    return;
  }
  if (g_str_equal(method, "close")) {
    gtk_window_close(window);
  } else if (g_str_equal(method, "minimize")) {
    gtk_window_iconify(window);
  } else if (g_str_equal(method, "maximize")) {
    if (gtk_window_is_maximized(window)) gtk_window_unmaximize(window);
    else gtk_window_maximize(window);
  } else if (g_str_equal(method, "drag")) {
    GdkDisplay* display = gtk_widget_get_display(GTK_WIDGET(window));
    GdkDevice* pointer = gdk_seat_get_pointer(gdk_display_get_default_seat(display));
    gint x, y;
    gdk_device_get_position(pointer, nullptr, &x, &y);
    gtk_window_begin_move_drag(window, 1, x, y, GDK_CURRENT_TIME);
  } else if (g_str_equal(method, "openUrl")) {
    FlValue* args = fl_method_call_get_args(call);
    const gchar* uri = fl_value_get_type(args) == FL_VALUE_TYPE_STRING
        ? fl_value_get_string(args) : nullptr;
    const gboolean web = uri && (g_str_has_prefix(uri, "https://") || g_str_has_prefix(uri, "http://"));
    const gboolean file = uri && g_str_has_prefix(uri, "file://");
    if (!web && !file) {
      fl_method_call_respond_error(call, "invalid_url", "Unsupported URL", nullptr, nullptr);
      return;
    }
    g_autoptr(GError) error = nullptr;
    if (file) {
      g_autofree gchar* host = nullptr;
      g_autofree gchar* path = g_filename_from_uri(uri, &host, &error);
      if (!path || (host && *host && !g_str_equal(host, "localhost")) ||
          !g_file_test(path, G_FILE_TEST_EXISTS)) {
        fl_method_call_respond_error(call, "invalid_file", "Local file is unavailable", nullptr, nullptr);
        return;
      }
    }
    if (!gtk_show_uri_on_window(window, uri, GDK_CURRENT_TIME, &error)) {
      fl_method_call_respond_error(call, "open_url", error->message, nullptr, nullptr);
      return;
    }
  } else if (g_str_equal(method, "clipboardHasImage")) {
    result = fl_value_new_bool(gtk_clipboard_wait_is_image_available(
        gtk_clipboard_get(GDK_SELECTION_CLIPBOARD)));
  } else {
    fl_method_call_respond_not_implemented(call, nullptr);
    return;
  }
  fl_method_call_respond_success(call, result, nullptr);
}

// Implements GApplication::activate.
static void my_application_activate(GApplication* application) {
  MyApplication* self = MY_APPLICATION(application);

  GtkWindow* window =
      GTK_WINDOW(gtk_application_window_new(GTK_APPLICATION(application)));
  g_autoptr(GKeyFile) saved = g_key_file_new();
  g_autofree gchar* state_path = window_state_path();
  gboolean has_state = g_key_file_load_from_file(saved, state_path, G_KEY_FILE_NONE, nullptr);
  gint width = has_state ? g_key_file_get_integer(saved, "window", "width", nullptr) : 1280;
  gint height = has_state ? g_key_file_get_integer(saved, "window", "height", nullptr) : 720;
  gtk_window_set_default_size(window, CLAMP(width, 320, 8192), CLAMP(height, 240, 8192));
  gtk_window_set_decorated(window, FALSE);
  if (has_state && g_key_file_get_boolean(saved, "window", "fullscreen", nullptr))
    gtk_window_fullscreen(window);
  else if (!has_state || g_key_file_get_boolean(saved, "window", "maximized", nullptr))
    gtk_window_maximize(window);
  g_signal_connect(window, "delete-event", G_CALLBACK(save_window_state), nullptr);

  // If you want to use a header bar, uncomment the following lines.
  // Header bars are commonly used in GNOME based desktop environments and
  // allow additional widgets to be added to the title bar.
  // See https://docs.gtk.org/gtk3/class.HeaderBar.html
  // GtkHeaderBar* header_bar = GTK_HEADER_BAR(gtk_header_bar_new());
  // gtk_widget_show(GTK_WIDGET(header_bar));
  // gtk_header_bar_set_show_close_button(header_bar, TRUE);
  // gtk_window_set_titlebar(window, GTK_WIDGET(header_bar));

  gtk_window_set_title(window, "SLON Flutter");

  g_autoptr(FlDartProject) project = fl_dart_project_new();
  fl_dart_project_set_dart_entrypoint_arguments(
      project, self->dart_entrypoint_arguments);

  FlView* view = fl_view_new(project);
  GdkRGBA background_color;
  // Background defaults to black, override it here if necessary, e.g. #00000000
  // for transparent.
  gdk_rgba_parse(&background_color, "#000000");
  fl_view_set_background_color(view, &background_color);
  gtk_widget_show(GTK_WIDGET(view));
  g_autoptr(FlStandardMethodCodec) codec = fl_standard_method_codec_new();
  g_autoptr(FlMethodChannel) channel = fl_method_channel_new(
      fl_engine_get_binary_messenger(fl_view_get_engine(view)),
      "slon/desktop", FL_METHOD_CODEC(codec));
  fl_method_channel_set_method_call_handler(channel, desktop_method, window, nullptr);
  GtkWidget* terminal = install_terminal(window, GTK_WIDGET(view), channel);

  // Show the window when Flutter renders.
  // Requires the view to be realized so we can start rendering.
  g_signal_connect_swapped(view, "first-frame", G_CALLBACK(first_frame_cb),
                           self);
  gtk_widget_realize(GTK_WIDGET(view));

  fl_register_plugins(FL_PLUGIN_REGISTRY(view));
  const GtkTargetEntry targets[] = {{const_cast<gchar*>("text/uri-list"), 0, 0}};
  gtk_drag_dest_set(terminal, GTK_DEST_DEFAULT_ALL, targets, 1, GDK_ACTION_COPY);
  g_object_set_data_full(G_OBJECT(terminal), "slon-desktop-channel", g_object_ref(channel), g_object_unref);
  g_signal_connect(terminal, "drag-data-received", G_CALLBACK(files_dropped), nullptr);

  gtk_widget_grab_focus(GTK_WIDGET(view));
}

// Implements GApplication::local_command_line.
static gboolean my_application_local_command_line(GApplication* application,
                                                  gchar*** arguments,
                                                  int* exit_status) {
  MyApplication* self = MY_APPLICATION(application);
  // Strip out the first argument as it is the binary name.
  self->dart_entrypoint_arguments = g_strdupv(*arguments + 1);

  g_autoptr(GError) error = nullptr;
  if (!g_application_register(application, nullptr, &error)) {
    g_warning("Failed to register: %s", error->message);
    *exit_status = 1;
    return TRUE;
  }

  g_application_activate(application);
  *exit_status = 0;

  return TRUE;
}

// Implements GApplication::startup.
static void my_application_startup(GApplication* application) {
  // MyApplication* self = MY_APPLICATION(object);

  // Perform any actions required at application startup.

  G_APPLICATION_CLASS(my_application_parent_class)->startup(application);
}

// Implements GApplication::shutdown.
static void my_application_shutdown(GApplication* application) {
  // MyApplication* self = MY_APPLICATION(object);

  // Perform any actions required at application shutdown.

  G_APPLICATION_CLASS(my_application_parent_class)->shutdown(application);
}

// Implements GObject::dispose.
static void my_application_dispose(GObject* object) {
  MyApplication* self = MY_APPLICATION(object);
  g_clear_pointer(&self->dart_entrypoint_arguments, g_strfreev);
  G_OBJECT_CLASS(my_application_parent_class)->dispose(object);
}

static void my_application_class_init(MyApplicationClass* klass) {
  G_APPLICATION_CLASS(klass)->activate = my_application_activate;
  G_APPLICATION_CLASS(klass)->local_command_line =
      my_application_local_command_line;
  G_APPLICATION_CLASS(klass)->startup = my_application_startup;
  G_APPLICATION_CLASS(klass)->shutdown = my_application_shutdown;
  G_OBJECT_CLASS(klass)->dispose = my_application_dispose;
}

static void my_application_init(MyApplication* self) {}

MyApplication* my_application_new() {
  // Set the program name to the application ID, which helps various systems
  // like GTK and desktop environments map this running application to its
  // corresponding .desktop file. This ensures better integration by allowing
  // the application to be recognized beyond its binary name.
  g_set_prgname(APPLICATION_ID);

  return MY_APPLICATION(g_object_new(my_application_get_type(),
                                     "application-id", APPLICATION_ID, "flags",
                                     G_APPLICATION_NON_UNIQUE, nullptr));
}
