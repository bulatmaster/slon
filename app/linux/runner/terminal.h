#pragma once
#include <flutter_linux/flutter_linux.h>
#include <gtk/gtk.h>

GtkWidget* install_terminal(GtkWindow*, GtkWidget*, FlMethodChannel*);
bool terminal_method(GtkWindow*, FlMethodCall*, FlValue**);
