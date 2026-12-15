/* Where a GTK4 program really draws its widgets, next to what it tells AT-SPI.
 *
 * Preloaded into the program by tools/gtk4truth.py. Every 1.5 s it writes one
 * line per mapped widget to $GTK4TRUTH_DIR/PID:
 *
 *     TYPE|x|y|w|h|reported x|reported y|reported w|reported h
 *
 * in window pixels. "Really" is gtk_widget_compute_bounds() to the toplevel,
 * which knows about padding; "reported" repeats the sum GTK's GetExtents does
 * (gtkatspiutils.c). Popups are windows of their own and are left out. */
#include <gtk/gtk.h>
#include <math.h>

static void line(GtkWidget *w, GtkWidget *root, FILE *f) {
  graphene_rect_t real;
  if (!gtk_widget_compute_bounds(w, root, &real))
    return;
  int sx = 0, sy = 0, sw = 0, sh = 0;
  GtkAccessible *a = g_object_ref(GTK_ACCESSIBLE(w));
  for (int first = 1; a; first = 0) {
    int x, y, aw, ah;
    if (!gtk_accessible_get_bounds(a, &x, &y, &aw, &ah)) {
      g_object_unref(a);
      break;
    }
    sx += x;
    sy += y;
    if (first) {
      sw = aw;
      sh = ah;
    }
    GtkAccessible *parent = gtk_accessible_get_accessible_parent(a);
    g_object_unref(a);
    a = parent;
  }
  fprintf(f, "%s|%d|%d|%d|%d|%d|%d|%d|%d\n", G_OBJECT_TYPE_NAME(w),
          (int)floorf(real.origin.x), (int)floorf(real.origin.y),
          (int)real.size.width, (int)real.size.height, sx, sy, sw, sh);
}

static void walk(GtkWidget *w, GtkWidget *root, FILE *f) {
  if (!gtk_widget_get_mapped(w) || (w != root && GTK_IS_NATIVE(w)))
    return;
  line(w, root, f);
  for (GtkWidget *c = gtk_widget_get_first_child(w); c;
       c = gtk_widget_get_next_sibling(c))
    walk(c, root, f);
}

static gboolean dump(gpointer data) {
  (void)data;
  char *path = g_strdup_printf("%s/%d", g_getenv("GTK4TRUTH_DIR"), getpid());
  char *part = g_strconcat(path, ".part", NULL);
  FILE *f = fopen(part, "w");
  if (f) {
    GListModel *tops = gtk_window_get_toplevels();
    for (guint i = 0; i < g_list_model_get_n_items(tops); i++) {
      GtkWidget *top = g_list_model_get_item(tops, i);
      walk(top, top, f);
      g_object_unref(top);
    }
    fclose(f);
    rename(part, path);
  }
  g_free(part);
  g_free(path);
  return G_SOURCE_CONTINUE;
}

static gboolean arm(gpointer data) {
  (void)data;
  if (!gtk_is_initialized())
    return G_SOURCE_CONTINUE;
  g_timeout_add(1500, dump, NULL);
  return G_SOURCE_REMOVE;
}

__attribute__((constructor)) static void start(void) {
  if (g_getenv("GTK4TRUTH_DIR"))
    g_timeout_add(500, arm, NULL);
}
