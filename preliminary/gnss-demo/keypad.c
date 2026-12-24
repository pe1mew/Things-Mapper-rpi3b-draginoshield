// SPDX-License-Identifier: GPL-3.0-only
// Additional permission: see license.md (GPLv3 section 7)
/**
 * @file keypad.c
 * @brief Small movable on-screen keypad for GTK3 touch interfaces.
 */

#include "keypad.h"

#define KEY_COLUMNS 10
#define EDGE_MARGIN 8

static const char *const key_rows[] = {
    "1234567890",
    "qwertyuiop",
    "asdfghjkl/",
    "zxcvbnm.-_",
};

static GtkWidget *overlay_widget;
static GtkWidget *panel;
static GtkWidget *handle;
static GtkWidget *btn_shift;
static GtkWidget *letter_buttons[G_N_ELEMENTS(key_rows) * KEY_COLUMNS];
static int letter_count = 0;
static GtkEntry *target;
static GSList *entries;      /* attached GtkEntry widgets */

/* Top-left corner in overlay coordinates; negative until first placed. */
static int pos_x = -1;
static int pos_y = -1;
static int drag_origin_x;
static int drag_origin_y;

/** Translate a point in widget "from" to another widget; FALSE when outside it. */
static gboolean point_in_widget(GtkWidget *from, GtkWidget *widget, double x, double y, int *wx, int *wy)
{
    return gtk_widget_is_visible(widget) &&
           gtk_widget_translate_coordinates(from, widget, (int)x, (int)y, wx, wy) &&
           *wx >= 0 && *wy >= 0 &&
           *wx < gtk_widget_get_allocated_width(widget) &&
           *wy < gtk_widget_get_allocated_height(widget);
}

/** Place the keypad at its position, kept fully inside the overlay. */
static gboolean on_get_child_position(GtkOverlay *overlay, GtkWidget *child,
                                      GdkRectangle *rect, gpointer user_data)
{
    (void)user_data;
    if (child != panel || !gtk_widget_get_visible(child)) {
        return FALSE;
    }

    GtkRequisition size;
    gtk_widget_get_preferred_size(child, NULL, &size);
    int max_x = MAX(0, gtk_widget_get_allocated_width(GTK_WIDGET(overlay)) - size.width);
    int max_y = MAX(0, gtk_widget_get_allocated_height(GTK_WIDGET(overlay)) - size.height);

    if (pos_x < 0) {
        /* First use: bottom right, clear of the fields at the top. */
        pos_x = max_x - EDGE_MARGIN;
        pos_y = max_y - EDGE_MARGIN;
    }
    pos_x = CLAMP(pos_x, 0, max_x);
    pos_y = CLAMP(pos_y, 0, max_y);

    rect->x = pos_x;
    rect->y = pos_y;
    rect->width = size.width;
    rect->height = size.height;
    return TRUE;
}

/*
 * The drag gesture sits on the overlay, not on the title bar: the overlay does
 * not move, so its coordinates stay stable while the keypad does.
 */
static void on_drag_begin(GtkGestureDrag *gesture, double x, double y, gpointer user_data)
{
    (void)user_data;
    int hx, hy;

    if (!point_in_widget(overlay_widget, handle, x, y, &hx, &hy)) {
        gtk_gesture_set_state(GTK_GESTURE(gesture), GTK_EVENT_SEQUENCE_DENIED);
        return;
    }
    drag_origin_x = pos_x;
    drag_origin_y = pos_y;
    gtk_gesture_set_state(GTK_GESTURE(gesture), GTK_EVENT_SEQUENCE_CLAIMED);
}

static void on_drag_update(GtkGestureDrag *gesture, double dx, double dy, gpointer user_data)
{
    (void)gesture;
    (void)user_data;
    pos_x = MAX(0, drag_origin_x + (int)dx);
    pos_y = MAX(0, drag_origin_y + (int)dy);
    gtk_widget_queue_allocate(overlay_widget);
}

static void on_shift_toggled(GtkToggleButton *button, gpointer user_data)
{
    (void)user_data;
    gboolean upper = gtk_toggle_button_get_active(button);
    for (int i = 0; i < letter_count; i++) {
        const char *label = gtk_button_get_label(GTK_BUTTON(letter_buttons[i]));
        char text[2] = { upper ? g_ascii_toupper(label[0]) : g_ascii_tolower(label[0]), '\0' };
        gtk_button_set_label(GTK_BUTTON(letter_buttons[i]), text);
    }
}

static void on_key_clicked(GtkButton *button, gpointer user_data)
{
    (void)user_data;
    if (!target) {
        return;
    }
    /* "insert-at-cursor" does not replace a selection by itself. */
    gtk_editable_delete_selection(GTK_EDITABLE(target));
    g_signal_emit_by_name(target, "insert-at-cursor", gtk_button_get_label(button));
    gtk_toggle_button_set_active(GTK_TOGGLE_BUTTON(btn_shift), FALSE);  /* one-shot */
}

static void on_backspace_clicked(GtkButton *button, gpointer user_data)
{
    (void)button;
    (void)user_data;
    if (target) {
        g_signal_emit_by_name(target, "backspace");
    }
}

/** Move the cursor by the step passed as user data (-1 or 1). */
static void on_cursor_clicked(GtkButton *button, gpointer user_data)
{
    (void)button;
    if (target) {
        g_signal_emit_by_name(target, "move-cursor", GTK_MOVEMENT_VISUAL_POSITIONS,
                              GPOINTER_TO_INT(user_data), FALSE);
    }
}

static void on_done_clicked(GtkButton *button, gpointer user_data)
{
    (void)button;
    (void)user_data;
    keypad_hide();
}

/** Put the cursor at the tapped character. */
static void place_cursor(GtkEntry *entry, double x)
{
    PangoLayout *layout = gtk_entry_get_layout(entry);
    const char *text = pango_layout_get_text(layout);
    int offset_x, index, trailing;

    gtk_entry_get_layout_offsets(entry, &offset_x, NULL);
    pango_layout_xy_to_index(layout, ((int)x - offset_x) * PANGO_SCALE, 0, &index, &trailing);
    gtk_editable_set_position(GTK_EDITABLE(entry),
                              (int)g_utf8_pointer_to_offset(text, text + index) + trailing);
}

/*
 * This gesture sits on the toplevel window: taps on the padding around the
 * text of a GtkEntry go there and never reach the entry or the overlay.
 */
static void on_window_pressed(GtkGestureMultiPress *gesture, int n_press,
                               double x, double y, gpointer user_data)
{
    (void)n_press;
    (void)user_data;
    GtkWidget *window = gtk_event_controller_get_widget(GTK_EVENT_CONTROLLER(gesture));
    int wx, wy;

    if (point_in_widget(window, panel, x, y, &wx, &wy)) {
        return;     /* the keypad covers whatever is below it */
    }
    GSList *item = entries;
    while (item && !(gtk_widget_is_sensitive(item->data) &&
                     point_in_widget(window, item->data, x, y, &wx, &wy))) {
        item = item->next;
    }
    if (!item) {
        return;
    }
    target = GTK_ENTRY(item->data);
    gtk_widget_show(panel);

    /*
     * On a touch, GtkEntry pops up a cut/copy bubble and cursor handles that lie
     * on top of the keypad and block its keys. Handle the tap here instead.
     */
    GdkEventSequence *sequence =
        gtk_gesture_single_get_current_sequence(GTK_GESTURE_SINGLE(gesture));
    const GdkEvent *event = gtk_gesture_get_last_event(GTK_GESTURE(gesture), sequence);
    GdkDevice *device = event ? gdk_event_get_source_device(event) : NULL;
    if (device && gdk_device_get_source(device) == GDK_SOURCE_TOUCHSCREEN) {
        gtk_gesture_set_state(GTK_GESTURE(gesture), GTK_EVENT_SEQUENCE_CLAIMED);
        gtk_entry_grab_focus_without_selecting(target);
        place_cursor(target, wx);
    }
}

/** Add a key that never takes the focus away from the entry. */
static void add_key(GtkGrid *grid, GtkWidget *button, int col, int row, int width)
{
    gtk_widget_set_can_focus(button, FALSE);
    gtk_widget_set_focus_on_click(button, FALSE);
    gtk_widget_set_hexpand(button, TRUE);
    gtk_grid_attach(grid, button, col, row, width, 1);
}

static void add_command(GtkGrid *grid, const char *label, GCallback callback, int step,
                        int col, int row, int width)
{
    GtkWidget *button = gtk_button_new_with_label(label);
    g_signal_connect(button, "clicked", callback, GINT_TO_POINTER(step));
    add_key(grid, button, col, row, width);
}

void keypad_init(GtkOverlay *overlay)
{
    overlay_widget = GTK_WIDGET(overlay);

    GtkCssProvider *css = gtk_css_provider_new();
    gtk_css_provider_load_from_data(css,
        ".keypad { background: #d5d8dc; border: 1px solid #7f8c8d; padding: 3px; }"
        ".keypad button { min-width: 34px; min-height: 36px; padding: 0 2px; font-size: 13pt; }"
        ".keypad-handle { background: #566573; color: #ffffff; min-height: 30px; }",
        -1, NULL);
    gtk_style_context_add_provider_for_screen(gdk_screen_get_default(),
        GTK_STYLE_PROVIDER(css), GTK_STYLE_PROVIDER_PRIORITY_APPLICATION);
    g_object_unref(css);

    panel = gtk_box_new(GTK_ORIENTATION_VERTICAL, 3);
    gtk_style_context_add_class(gtk_widget_get_style_context(panel), "keypad");

    handle = gtk_label_new("⠿  drag to move  ⠿");
    gtk_style_context_add_class(gtk_widget_get_style_context(handle), "keypad-handle");
    gtk_box_pack_start(GTK_BOX(panel), handle, FALSE, FALSE, 0);

    GtkWidget *grid = gtk_grid_new();
    gtk_grid_set_column_homogeneous(GTK_GRID(grid), TRUE);
    gtk_grid_set_row_spacing(GTK_GRID(grid), 2);
    gtk_grid_set_column_spacing(GTK_GRID(grid), 2);
    gtk_box_pack_start(GTK_BOX(panel), grid, TRUE, TRUE, 0);

    int rows = (int)G_N_ELEMENTS(key_rows);
    for (int r = 0; r < rows; r++) {
        for (int c = 0; c < KEY_COLUMNS; c++) {
            char text[2] = { key_rows[r][c], '\0' };
            GtkWidget *button = gtk_button_new_with_label(text);
            g_signal_connect(button, "clicked", G_CALLBACK(on_key_clicked), NULL);
            add_key(GTK_GRID(grid), button, c, r, 1);
            if (g_ascii_isalpha(text[0])) {
                letter_buttons[letter_count++] = button;
            }
        }
    }

    btn_shift = gtk_toggle_button_new_with_label("Shift");
    g_signal_connect(btn_shift, "toggled", G_CALLBACK(on_shift_toggled), NULL);
    add_key(GTK_GRID(grid), btn_shift, 0, rows, 2);
    add_command(GTK_GRID(grid), "◀", G_CALLBACK(on_cursor_clicked), -1, 2, rows, 1);
    add_command(GTK_GRID(grid), "▶", G_CALLBACK(on_cursor_clicked), 1, 3, rows, 1);
    add_command(GTK_GRID(grid), "Delete", G_CALLBACK(on_backspace_clicked), 0, 4, rows, 3);
    add_command(GTK_GRID(grid), "Done", G_CALLBACK(on_done_clicked), 0, 7, rows, 3);

    /* Children visible, panel itself hidden until an entry is tapped. */
    gtk_widget_show_all(panel);
    gtk_widget_hide(panel);
    gtk_widget_set_no_show_all(panel, TRUE);

    g_signal_connect(overlay, "get-child-position", G_CALLBACK(on_get_child_position), NULL);
    gtk_overlay_add_overlay(overlay, panel);

    GtkGesture *drag = gtk_gesture_drag_new(overlay_widget);
    gtk_event_controller_set_propagation_phase(GTK_EVENT_CONTROLLER(drag), GTK_PHASE_CAPTURE);
    g_signal_connect(drag, "drag-begin", G_CALLBACK(on_drag_begin), NULL);
    g_signal_connect(drag, "drag-update", G_CALLBACK(on_drag_update), NULL);
    g_object_set_data_full(G_OBJECT(overlay), "keypad-drag", drag, g_object_unref);

    /* Capture phase: see the tap before the entry's own touch handling does. */
    GtkGesture *press = gtk_gesture_multi_press_new(gtk_widget_get_toplevel(overlay_widget));
    gtk_event_controller_set_propagation_phase(GTK_EVENT_CONTROLLER(press), GTK_PHASE_CAPTURE);
    g_signal_connect(press, "pressed", G_CALLBACK(on_window_pressed), NULL);
    g_object_set_data_full(G_OBJECT(overlay), "keypad-press", press, g_object_unref);
}

void keypad_attach(GtkEntry *entry)
{
    entries = g_slist_prepend(entries, entry);
}

void keypad_hide(void)
{
    if (panel) {
        gtk_widget_hide(panel);
    }
    target = NULL;
}
