// SPDX-License-Identifier: GPL-3.0-only
// Additional permission: see license.md (GPLv3 section 7)

/**
 * @file gnssGUI.c
 * @brief GTK3-based GNSS GUI Monitor for Dragino LoRa GPS HAT.
 *
 * This application provides a desktop GUI to display real-time GNSS data from the Quectel L80-R GPS receiver.
 * It reuses NMEA parsing logic from gnss/gnss.c and communicates with the receiver over a serial port.
 *
 * @doxyblock
 * @mainpage GNSS GUI Monitor
 *
 * @section intro_sec Introduction
 * This program displays GNSS data in real time using a GTK3 interface. It supports NMEA parsing, serial configuration, and live statistics.
 *
 * @section serial_conf Serial Configuration
 * - Device: /dev/ttyAMA0 (default)
 * - Baud:   9600
 * - Format: 8N1
 *
 * @author Remko Welling (with Claude)
 * @date 2026
 * @enddoxyblock
 */

#include <stdio.h>
#include <stdlib.h>
#include <stdint.h>
#include <stdbool.h>
#include <string.h>
#include <fcntl.h>
#include <unistd.h>
#include <errno.h>
#include <termios.h>
#include <getopt.h>
#include <math.h>
#include <gtk/gtk.h>

#include "keypad.h"

/* NMEA buffer size */
#define NMEA_BUFFER_SIZE    256
#define FIELD_BUFFER_SIZE   32

/* Default serial device */
static const char *serial_device = "/dev/ttyAMA0";
static int serial_baud = 9600;
static int serial_fd = -1;
static bool serial_connected = false;

/* NMEA line buffer */
static char nmea_buffer[NMEA_BUFFER_SIZE];
static int nmea_buf_pos = 0;

/* Supported baud rates for the combo box */
static const int baud_rates[] = { 4800, 9600, 19200, 38400, 57600, 115200 };


/**
 * @struct gps_data_t
 * @brief Structure holding parsed GNSS data and statistics.
 */
typedef struct {
    double latitude;         /**< Latitude in decimal degrees. */
    double longitude;        /**< Longitude in decimal degrees. */
    char lat_dir;            /**< Latitude direction ('N' or 'S'). */
    char lon_dir;            /**< Longitude direction ('E' or 'W'). */
    double altitude;         /**< Altitude above sea level. */
    char alt_unit;           /**< Altitude unit (usually 'M'). */
    double speed_knots;      /**< Speed over ground in knots. */
    double heading;          /**< Heading in degrees. */
    int hour;                /**< UTC hour. */
    int minute;              /**< UTC minute. */
    int second;              /**< UTC second. */
    int millisecond;         /**< UTC millisecond. */
    int day;                 /**< Day of month. */
    int month;               /**< Month. */
    int year;                /**< Year (4 digits). */
    int fix_quality;         /**< Fix quality (0=invalid, 1=GPS, 2=DGPS, etc). */
    int satellites;          /**< Number of satellites in use. */
    double hdop;             /**< Horizontal dilution of precision. */
    bool valid;              /**< True if fix is valid. */
    int gpgga_count;         /**< Number of GPGGA sentences parsed. */
    int gprmc_count;         /**< Number of GPRMC sentences parsed. */
    int valid_count;         /**< Number of valid fixes. */
    int invalid_count;       /**< Number of invalid fixes. */
} gps_data_t;

static gps_data_t gps_data = {0};

/* GTK UI labels */
static GtkWidget *lbl_fix_status;
static GtkWidget *lbl_latitude;
static GtkWidget *lbl_longitude;
static GtkWidget *lbl_altitude;
static GtkWidget *lbl_speed;
static GtkWidget *lbl_heading;
static GtkWidget *lbl_utc;
static GtkWidget *lbl_date;
static GtkWidget *lbl_satellites;
static GtkWidget *lbl_hdop;
static GtkWidget *lbl_fix_type;
static GtkWidget *lbl_gga_count;
static GtkWidget *lbl_rmc_count;
static GtkWidget *lbl_valid_count;
static GtkWidget *lbl_invalid_count;

/* Connection configuration widgets */
static GtkWidget *entry_device;
static GtkWidget *combo_baud;
static GtkWidget *btn_connect;

/* NMEA viewer window */
static GtkWidget *nmea_window = NULL;
static GtkTextBuffer *nmea_textbuf = NULL;
static GtkWidget *nmea_textview = NULL;
static GtkWidget *nmea_lbl_count = NULL;
static int nmea_line_count = 0;
#define NMEA_MAX_LINES  1000

/* GIOChannel for serial port */
static GIOChannel *serial_channel = NULL;
static guint serial_watch_id = 0;

/* ========================================================================
 * NMEA Parsing (reused from gnss/gnss.c)
 * ======================================================================== */

/**
 * @brief Calculate NMEA checksum for a sentence.
 *
 * @param sentence NMEA sentence string (starting with '$').
 * @return Calculated checksum (XOR of all chars between '$' and '*').
 */
static uint8_t nmea_checksum(const char *sentence)
{
    uint8_t checksum = 0;
    const char *p = sentence;

    if (*p == '$') p++;

    while (*p && *p != '*') {
        checksum ^= *p++;
    }

    return checksum;
}

/**
 * @brief Validate the checksum of an NMEA sentence.
 *
 * @param sentence NMEA sentence string.
 * @return true if checksum matches, false otherwise.
 */
static bool nmea_validate(const char *sentence)
{
    const char *asterisk = strchr(sentence, '*');
    if (!asterisk || strlen(asterisk) < 3) {
        return false;
    }

    uint8_t calc_checksum = nmea_checksum(sentence);
    uint8_t recv_checksum = (uint8_t)strtol(asterisk + 1, NULL, 16);

    return calc_checksum == recv_checksum;
}

/**
 * @brief Extract a field from an NMEA sentence.
 *
 * @param sentence NMEA sentence string.
 * @param field_num 0-indexed field number (0 = sentence type).
 * @param buffer Output buffer for the field.
 * @param buf_size Size of output buffer.
 * @return true if field was found, false otherwise.
 */
static bool nmea_get_field(const char *sentence, int field_num, char *buffer, size_t buf_size)
{
    const char *p = sentence;
    int current_field = 0;

    if (*p == '$') p++;

    while (*p && current_field < field_num) {
        if (*p == ',') current_field++;
        p++;
    }

    if (current_field != field_num) {
        buffer[0] = '\0';
        return false;
    }

    size_t i = 0;
    while (*p && *p != ',' && *p != '*' && i < buf_size - 1) {
        buffer[i++] = *p++;
    }
    buffer[i] = '\0';

    return i > 0;
}

/**
 * @brief Convert NMEA latitude/longitude to decimal degrees.
 *
 * @param nmea_coord Coordinate string (DDMM.MMMM or DDDMM.MMMM).
 * @param deg_digits Number of degree digits (2 for lat, 3 for lon).
 * @return Decimal degrees.
 */
static double nmea_to_decimal(const char *nmea_coord, int deg_digits)
{
    if (!nmea_coord || strlen(nmea_coord) < (size_t)(deg_digits + 2)) {
        return 0.0;
    }

    char deg_str[4] = {0};
    strncpy(deg_str, nmea_coord, deg_digits);
    double degrees = atof(deg_str);
    double minutes = atof(nmea_coord + deg_digits);

    return degrees + (minutes / 60.0);
}

/**
 * @brief Parse a GPGGA NMEA sentence (GPS Fix Data).
 *
 * @param sentence NMEA sentence string.
 * @return true if fix is valid, false otherwise.
 */
static bool parse_gpgga(const char *sentence)
{
    char field[FIELD_BUFFER_SIZE];

    gps_data.gpgga_count++;

    /* Field 1: UTC Time */
    if (nmea_get_field(sentence, 1, field, sizeof(field)) && strlen(field) >= 6) {
        gps_data.hour = (field[0] - '0') * 10 + (field[1] - '0');
        gps_data.minute = (field[2] - '0') * 10 + (field[3] - '0');
        gps_data.second = (field[4] - '0') * 10 + (field[5] - '0');
        if (strlen(field) > 7) {
            gps_data.millisecond = (int)(atof(field + 6) * 1000);
        }
    }

    /* Field 2: Latitude */
    if (nmea_get_field(sentence, 2, field, sizeof(field))) {
        gps_data.latitude = nmea_to_decimal(field, 2);
    }

    /* Field 3: Latitude direction (N/S) */
    if (nmea_get_field(sentence, 3, field, sizeof(field))) {
        gps_data.lat_dir = field[0];
        if (gps_data.lat_dir == 'S') {
            gps_data.latitude = -gps_data.latitude;
        }
    }

    /* Field 4: Longitude */
    if (nmea_get_field(sentence, 4, field, sizeof(field))) {
        gps_data.longitude = nmea_to_decimal(field, 3);
    }

    /* Field 5: Longitude direction (E/W) */
    if (nmea_get_field(sentence, 5, field, sizeof(field))) {
        gps_data.lon_dir = field[0];
        if (gps_data.lon_dir == 'W') {
            gps_data.longitude = -gps_data.longitude;
        }
    }

    /* Field 6: Fix quality */
    if (nmea_get_field(sentence, 6, field, sizeof(field))) {
        gps_data.fix_quality = atoi(field);
    }

    /* Field 7: Number of satellites */
    if (nmea_get_field(sentence, 7, field, sizeof(field))) {
        gps_data.satellites = atoi(field);
    }

    /* Field 8: HDOP */
    if (nmea_get_field(sentence, 8, field, sizeof(field))) {
        gps_data.hdop = atof(field);
    }

    /* Field 9: Altitude */
    if (nmea_get_field(sentence, 9, field, sizeof(field))) {
        gps_data.altitude = atof(field);
    }

    /* Field 10: Altitude unit */
    if (nmea_get_field(sentence, 10, field, sizeof(field))) {
        gps_data.alt_unit = field[0];
    }

    gps_data.valid = (gps_data.fix_quality > 0);

    if (gps_data.valid) {
        gps_data.valid_count++;
    } else {
        gps_data.invalid_count++;
    }

    return gps_data.valid;
}

/**
 * @brief Parse a GPRMC NMEA sentence (Recommended Minimum).
 *
 * @param sentence NMEA sentence string.
 * @return true if parsed successfully.
 */
static bool parse_gprmc(const char *sentence)
{
    char field[FIELD_BUFFER_SIZE];

    gps_data.gprmc_count++;

    /* Field 7: Speed over ground (knots) */
    if (nmea_get_field(sentence, 7, field, sizeof(field))) {
        gps_data.speed_knots = atof(field);
    }

    /* Field 8: Track angle (heading) */
    if (nmea_get_field(sentence, 8, field, sizeof(field))) {
        gps_data.heading = atof(field);
    }

    /* Field 9: Date (ddmmyy) */
    if (nmea_get_field(sentence, 9, field, sizeof(field)) && strlen(field) >= 6) {
        gps_data.day = (field[0] - '0') * 10 + (field[1] - '0');
        gps_data.month = (field[2] - '0') * 10 + (field[3] - '0');
        gps_data.year = 2000 + (field[4] - '0') * 10 + (field[5] - '0');
    }

    return true;
}

/**
 * @brief Process a complete NMEA sentence and update GNSS data.
 *
 * @param sentence NMEA sentence string.
 */
static void process_nmea(const char *sentence)
{
    if (!nmea_validate(sentence)) {
        return;
    }

    if (strncmp(sentence + 1, "GPGGA", 5) == 0 ||
        strncmp(sentence + 1, "GNGGA", 5) == 0) {
        parse_gpgga(sentence);
    } else if (strncmp(sentence + 1, "GPRMC", 5) == 0 ||
               strncmp(sentence + 1, "GNRMC", 5) == 0) {
        parse_gprmc(sentence);
    }
}

/* ========================================================================
 * Serial Port
 * ======================================================================== */

/* Forward declaration — needed by serial_connect() */
static gboolean on_serial_data(GIOChannel *channel, GIOCondition condition,
                               gpointer user_data);

/**
 * @brief Initialize the serial port for GNSS communication.
 *
 * @param device Serial device path.
 * @param baud Baud rate.
 * @return 0 on success, -1 on error.
 */
static int serial_init(const char *device, int baud)
{
    struct termios tty;
    speed_t speed;

    serial_fd = open(device, O_RDWR | O_NOCTTY | O_NONBLOCK);
    if (serial_fd < 0) {
        fprintf(stderr, "Failed to open %s: %s\n", device, strerror(errno));
        return -1;
    }

    if (tcgetattr(serial_fd, &tty) != 0) {
        fprintf(stderr, "Failed to get serial attributes: %s\n", strerror(errno));
        close(serial_fd);
        return -1;
    }

    switch (baud) {
        case 4800:   speed = B4800;   break;
        case 9600:   speed = B9600;   break;
        case 19200:  speed = B19200;  break;
        case 38400:  speed = B38400;  break;
        case 57600:  speed = B57600;  break;
        case 115200: speed = B115200; break;
        default:     speed = B9600;   break;
    }

    cfsetispeed(&tty, speed);
    cfsetospeed(&tty, speed);

    /* 8N1, no flow control */
    tty.c_cflag &= ~PARENB;
    tty.c_cflag &= ~CSTOPB;
    tty.c_cflag &= ~CSIZE;
    tty.c_cflag |= CS8;
    tty.c_cflag &= ~CRTSCTS;
    tty.c_cflag |= CREAD | CLOCAL;

    /* Raw input mode */
    tty.c_lflag &= ~(ICANON | ECHO | ECHOE | ISIG);

    /* Raw output mode */
    tty.c_oflag &= ~OPOST;

    /* No software flow control */
    tty.c_iflag &= ~(IXON | IXOFF | IXANY);
    tty.c_iflag &= ~(IGNBRK | BRKINT | PARMRK | ISTRIP | INLCR | IGNCR | ICRNL);

    /* Non-blocking: return immediately */
    tty.c_cc[VMIN] = 0;
    tty.c_cc[VTIME] = 0;

    if (tcsetattr(serial_fd, TCSANOW, &tty) != 0) {
        fprintf(stderr, "Failed to set serial attributes: %s\n", strerror(errno));
        close(serial_fd);
        return -1;
    }

    tcflush(serial_fd, TCIOFLUSH);

    printf("Serial port initialized: %s @ %d baud\n", device, baud);
    return 0;
}

/**
 * @brief Close the serial port and clean up resources.
 */
static void serial_close(void)
{
    if (serial_watch_id > 0) {
        g_source_remove(serial_watch_id);
        serial_watch_id = 0;
    }
    if (serial_channel) {
        g_io_channel_unref(serial_channel);
        serial_channel = NULL;
    }
    if (serial_fd >= 0) {
        close(serial_fd);
        serial_fd = -1;
    }
    serial_connected = false;
    nmea_buf_pos = 0;
}

/**
 * @brief Open the serial port and set up the GIOChannel watch.
 *
 * @param device Serial device path.
 * @param baud Baud rate.
 * @return 0 on success, -1 on error.
 */
static int serial_connect(const char *device, int baud)
{
    if (serial_init(device, baud) < 0) {
        return -1;
    }

    serial_channel = g_io_channel_unix_new(serial_fd);
    g_io_channel_set_encoding(serial_channel, NULL, NULL);
    g_io_channel_set_buffered(serial_channel, FALSE);
    serial_watch_id = g_io_add_watch(serial_channel,
                                     G_IO_IN | G_IO_ERR | G_IO_HUP,
                                     on_serial_data, NULL);
    serial_connected = true;
    return 0;
}

/**
 * @brief Disconnect from serial port and reset GNSS data.
 */
static void serial_disconnect(void)
{
    serial_close();
    memset(&gps_data, 0, sizeof(gps_data));
}

/* ========================================================================
 * Helper strings (reused from gnss/gnss.c)
 * ======================================================================== */

/**
 * @brief Get a human-readable string for fix quality.
 *
 * @param quality Fix quality code (0=invalid, 1=GPS, 2=DGPS, etc).
 * @return String description of fix quality.
 */
static const char *get_fix_quality_str(int quality)
{
    switch (quality) {
        case 0:  return "No fix";
        case 1:  return "GPS fix";
        case 2:  return "DGPS fix";
        case 3:  return "PPS fix";
        case 4:  return "RTK fix";
        case 5:  return "Float RTK";
        case 6:  return "Estimated";
        case 7:  return "Manual";
        case 8:  return "Simulation";
        default: return "Unknown";
    }
}

/**
 * @brief Get a human-readable string for HDOP quality.
 *
 * @param hdop Horizontal dilution of precision value.
 * @return String description of HDOP quality.
 */
static const char *get_hdop_quality(double hdop)
{
    if (hdop < 1.0)  return "Ideal";
    if (hdop < 2.0)  return "Excellent";
    if (hdop < 5.0)  return "Good";
    if (hdop < 10.0) return "Moderate";
    if (hdop < 20.0) return "Fair";
    return "Poor";
}

/* ========================================================================
 * NMEA Viewer Window
 * ======================================================================== */

/*
 * Append a line to the NMEA text view (if open).
 * Trims the buffer to NMEA_MAX_LINES and auto-scrolls to the end.
 */
/**
 * @brief Append a line to the NMEA text view, trimming and scrolling as needed.
 *
 * @param line NMEA sentence to append.
 */
static void nmea_window_append(const char *line)
{
    if (!nmea_textbuf) return;

    /* Strip trailing CR/LF for clean display */
    size_t len = strlen(line);
    char clean[NMEA_BUFFER_SIZE];
    if (len >= sizeof(clean)) len = sizeof(clean) - 1;
    memcpy(clean, line, len);
    while (len > 0 && (clean[len - 1] == '\r' || clean[len - 1] == '\n'))
        len--;
    clean[len] = '\0';
    if (len == 0) return;

    GtkTextIter end;
    gtk_text_buffer_get_end_iter(nmea_textbuf, &end);

    /* Add newline before appending if buffer is not empty */
    if (gtk_text_buffer_get_char_count(nmea_textbuf) > 0) {
        gtk_text_buffer_insert(nmea_textbuf, &end, "\n", 1);
    }
    gtk_text_buffer_insert(nmea_textbuf, &end, clean, -1);
    nmea_line_count++;

    /* Trim oldest lines if over limit */
    int total = gtk_text_buffer_get_line_count(nmea_textbuf);
    if (total > NMEA_MAX_LINES) {
        GtkTextIter start, trim_end;
        gtk_text_buffer_get_start_iter(nmea_textbuf, &start);
        gtk_text_buffer_get_iter_at_line(nmea_textbuf, &trim_end,
                                         total - NMEA_MAX_LINES);
        gtk_text_buffer_delete(nmea_textbuf, &start, &trim_end);
    }

    /* Auto-scroll to end */
    gtk_text_buffer_get_end_iter(nmea_textbuf, &end);
    GtkTextMark *mark = gtk_text_buffer_get_mark(nmea_textbuf, "end-mark");
    if (!mark) {
        mark = gtk_text_buffer_create_mark(nmea_textbuf, "end-mark", &end, FALSE);
    } else {
        gtk_text_buffer_move_mark(nmea_textbuf, mark, &end);
    }
    gtk_text_view_scroll_mark_onscreen(GTK_TEXT_VIEW(nmea_textview), mark);

    /* Update line counter */
    if (nmea_lbl_count) {
        char buf[64];
        snprintf(buf, sizeof(buf), "Lines: %d", nmea_line_count);
        gtk_label_set_text(GTK_LABEL(nmea_lbl_count), buf);
    }
}

/**
 * @brief Callback for the NMEA clear button. Clears the NMEA text buffer.
 *
 * @param widget The button widget.
 * @param user_data Unused.
 */
static void on_nmea_clear_clicked(GtkWidget *widget, gpointer user_data)
{
    (void)widget;
    (void)user_data;
    if (nmea_textbuf) {
        gtk_text_buffer_set_text(nmea_textbuf, "", 0);
        nmea_line_count = 0;
        if (nmea_lbl_count) {
            gtk_label_set_text(GTK_LABEL(nmea_lbl_count), "Lines: 0");
        }
    }
}

/*
 * Hide the NMEA window on close instead of destroying it,
 * so it can be re-shown with the button.
 */
/**
 * @brief Callback for closing the NMEA window. Hides instead of destroying.
 *
 * @param widget The window widget.
 * @param event The GDK event.
 * @param user_data Unused.
 * @return TRUE to prevent destroy, FALSE otherwise.
 */
static gboolean on_nmea_window_delete(GtkWidget *widget, GdkEvent *event,
                                      gpointer user_data)
{
    (void)event;
    (void)user_data;
    gtk_widget_hide(widget);
    return TRUE;    /* Prevent destroy */
}

/*
 * Create (once) or show the NMEA viewer window.
 */
/**
 * @brief Callback for the NMEA Data button. Shows or creates the NMEA window.
 *
 * @param widget The button widget.
 * @param user_data Unused.
 */
static void on_nmea_clicked(GtkWidget *widget, gpointer user_data)
{
    (void)widget;
    (void)user_data;

    if (nmea_window) {
        gtk_window_present(GTK_WINDOW(nmea_window));
        return;
    }

    nmea_window = gtk_window_new(GTK_WINDOW_TOPLEVEL);
    gtk_window_set_title(GTK_WINDOW(nmea_window), "NMEA Sentences");
    gtk_window_set_default_size(GTK_WINDOW(nmea_window), 600, 400);
    g_signal_connect(nmea_window, "delete-event",
                     G_CALLBACK(on_nmea_window_delete), NULL);

    GtkWidget *vbox = gtk_box_new(GTK_ORIENTATION_VERTICAL, 4);
    gtk_container_set_border_width(GTK_CONTAINER(vbox), 8);
    gtk_container_add(GTK_CONTAINER(nmea_window), vbox);

    /* Scrolled text view */
    GtkWidget *scrolled = gtk_scrolled_window_new(NULL, NULL);
    gtk_scrolled_window_set_policy(GTK_SCROLLED_WINDOW(scrolled),
                                   GTK_POLICY_AUTOMATIC, GTK_POLICY_AUTOMATIC);
    gtk_box_pack_start(GTK_BOX(vbox), scrolled, TRUE, TRUE, 0);

    nmea_textbuf = gtk_text_buffer_new(NULL);
    nmea_textview = gtk_text_view_new_with_buffer(nmea_textbuf);
    gtk_text_view_set_editable(GTK_TEXT_VIEW(nmea_textview), FALSE);
    gtk_text_view_set_cursor_visible(GTK_TEXT_VIEW(nmea_textview), FALSE);
    gtk_text_view_set_wrap_mode(GTK_TEXT_VIEW(nmea_textview), GTK_WRAP_NONE);

    /* Monospace font via CSS */
    GtkCssProvider *css = gtk_css_provider_new();
    gtk_css_provider_load_from_data(css,
        "textview { font-family: Monospace; font-size: 10pt; }", -1, NULL);
    gtk_style_context_add_provider(gtk_widget_get_style_context(nmea_textview),
        GTK_STYLE_PROVIDER(css), GTK_STYLE_PROVIDER_PRIORITY_APPLICATION);
    g_object_unref(css);

    gtk_container_add(GTK_CONTAINER(scrolled), nmea_textview);

    /* Bottom bar: Clear button + line count */
    GtkWidget *hbox = gtk_box_new(GTK_ORIENTATION_HORIZONTAL, 8);
    gtk_box_pack_start(GTK_BOX(vbox), hbox, FALSE, FALSE, 0);

    GtkWidget *btn_clear = gtk_button_new_with_label("Clear");
    g_signal_connect(btn_clear, "clicked", G_CALLBACK(on_nmea_clear_clicked), NULL);
    gtk_box_pack_start(GTK_BOX(hbox), btn_clear, FALSE, FALSE, 0);

    nmea_lbl_count = gtk_label_new("Lines: 0");
    gtk_widget_set_halign(nmea_lbl_count, GTK_ALIGN_END);
    gtk_box_pack_end(GTK_BOX(hbox), nmea_lbl_count, FALSE, FALSE, 0);

    gtk_widget_show_all(nmea_window);
}

/* ========================================================================
 * GTK Serial I/O Callback
 * ======================================================================== */

/*
 * Called by GTK event loop when data is available on the serial port.
 * Reads bytes, assembles NMEA sentences, and processes them.
 */
/**
 * @brief GTK serial I/O callback. Reads and processes serial data.
 *
 * @param channel GIOChannel for the serial port.
 * @param condition Condition flags.
 * @param user_data Unused.
 * @return TRUE to keep callback, FALSE to remove.
 */
static gboolean on_serial_data(GIOChannel *channel, GIOCondition condition,
                               gpointer user_data)
{
    (void)user_data;

    if (condition & (G_IO_ERR | G_IO_HUP | G_IO_NVAL)) {
        fprintf(stderr, "Serial port error or hangup\n");
        /* Clean up without removing the watch source (returning FALSE does that) */
        serial_watch_id = 0;
        if (serial_channel) {
            g_io_channel_unref(serial_channel);
            serial_channel = NULL;
        }
        if (serial_fd >= 0) {
            close(serial_fd);
            serial_fd = -1;
        }
        serial_connected = false;
        /* Update button/entries on next UI refresh */
        return FALSE;
    }

    int fd = g_io_channel_unix_get_fd(channel);
    char buf[256];
    ssize_t n = read(fd, buf, sizeof(buf));

    if (n <= 0) {
        return TRUE;
    }

    for (ssize_t i = 0; i < n; i++) {
        char c = buf[i];

        /* Start of new sentence */
        if (c == '$') {
            nmea_buf_pos = 0;
        }

        /* Store character */
        if (nmea_buf_pos < NMEA_BUFFER_SIZE - 1) {
            nmea_buffer[nmea_buf_pos++] = c;
        }

        /* End of sentence */
        if (c == '\n' || c == '\r') {
            if (nmea_buf_pos > 1) {
                nmea_buffer[nmea_buf_pos] = '\0';
                nmea_window_append(nmea_buffer);
                process_nmea(nmea_buffer);
            }
            nmea_buf_pos = 0;
        }
    }

    return TRUE;
}

/* ========================================================================
 * GTK UI Update
 * ======================================================================== */

/*
 * Called every 500ms to refresh all UI labels from gps_data.
 */
/**
 * @brief Periodic UI update callback. Refreshes all UI labels from GNSS data.
 *
 * @param user_data Unused.
 * @return TRUE to keep callback active.
 */
static gboolean update_ui(gpointer user_data)
{
    (void)user_data;
    char text[128];

    /* Fix status */
    if (gps_data.valid) {
        gtk_label_set_markup(GTK_LABEL(lbl_fix_status),
            "<span foreground='#00aa00' font_weight='bold' font='14'>"
            "● GPS Fix</span>");
    } else {
        gtk_label_set_markup(GTK_LABEL(lbl_fix_status),
            "<span foreground='#cc0000' font_weight='bold' font='14'>"
            "○ No Fix</span>");
    }

    /* Position */
    snprintf(text, sizeof(text), "%.6f°", gps_data.latitude);
    gtk_label_set_text(GTK_LABEL(lbl_latitude), text);

    snprintf(text, sizeof(text), "%.6f°", gps_data.longitude);
    gtk_label_set_text(GTK_LABEL(lbl_longitude), text);

    snprintf(text, sizeof(text), "%.1f m", gps_data.altitude);
    gtk_label_set_text(GTK_LABEL(lbl_altitude), text);

    /* Motion */
    snprintf(text, sizeof(text), "%.1f km/h", gps_data.speed_knots * 1.852);
    gtk_label_set_text(GTK_LABEL(lbl_speed), text);

    snprintf(text, sizeof(text), "%.1f°", gps_data.heading);
    gtk_label_set_text(GTK_LABEL(lbl_heading), text);

    /* Time/Date */
    snprintf(text, sizeof(text), "%02d:%02d:%02d",
             gps_data.hour, gps_data.minute, gps_data.second);
    gtk_label_set_text(GTK_LABEL(lbl_utc), text);

    if (gps_data.year > 0) {
        snprintf(text, sizeof(text), "%04d-%02d-%02d",
                 gps_data.year, gps_data.month, gps_data.day);
    } else {
        snprintf(text, sizeof(text), "----/--/--");
    }
    gtk_label_set_text(GTK_LABEL(lbl_date), text);

    /* Reception KPIs */
    snprintf(text, sizeof(text), "%d", gps_data.satellites);
    gtk_label_set_text(GTK_LABEL(lbl_satellites), text);

    snprintf(text, sizeof(text), "%.1f (%s)", gps_data.hdop,
             get_hdop_quality(gps_data.hdop));
    gtk_label_set_text(GTK_LABEL(lbl_hdop), text);

    gtk_label_set_text(GTK_LABEL(lbl_fix_type),
                       get_fix_quality_str(gps_data.fix_quality));

    /* Statistics */
    snprintf(text, sizeof(text), "%d", gps_data.gpgga_count);
    gtk_label_set_text(GTK_LABEL(lbl_gga_count), text);

    snprintf(text, sizeof(text), "%d", gps_data.gprmc_count);
    gtk_label_set_text(GTK_LABEL(lbl_rmc_count), text);

    snprintf(text, sizeof(text), "%d", gps_data.valid_count);
    gtk_label_set_text(GTK_LABEL(lbl_valid_count), text);

    snprintf(text, sizeof(text), "%d", gps_data.invalid_count);
    gtk_label_set_text(GTK_LABEL(lbl_invalid_count), text);

    /* Update connection bar state */
    if (serial_connected) {
        gtk_button_set_label(GTK_BUTTON(btn_connect), "Disconnect");
        gtk_widget_set_sensitive(entry_device, FALSE);
        gtk_widget_set_sensitive(combo_baud, FALSE);
        keypad_hide();
    } else {
        gtk_button_set_label(GTK_BUTTON(btn_connect), "Connect");
        gtk_widget_set_sensitive(entry_device, TRUE);
        gtk_widget_set_sensitive(combo_baud, TRUE);
    }

    return TRUE;    /* Keep calling */
}

/*
 * Connect/Disconnect button callback
 */
/**
 * @brief Callback for the Connect/Disconnect button.
 *
 * @param widget The button widget.
 * @param user_data The main window widget.
 */
static void on_connect_clicked(GtkWidget *widget, gpointer user_data)
{
    (void)widget;
    GtkWidget *window = GTK_WIDGET(user_data);

    if (serial_connected) {
        serial_disconnect();
    } else {
        const char *device = gtk_entry_get_text(GTK_ENTRY(entry_device));
        int baud_idx = gtk_combo_box_get_active(GTK_COMBO_BOX(combo_baud));
        int baud = (baud_idx >= 0 && baud_idx < (int)(sizeof(baud_rates)/sizeof(baud_rates[0])))
                   ? baud_rates[baud_idx] : 9600;

        if (serial_connect(device, baud) < 0) {
            GtkWidget *dialog = gtk_message_dialog_new(
                GTK_WINDOW(window),
                GTK_DIALOG_MODAL | GTK_DIALOG_DESTROY_WITH_PARENT,
                GTK_MESSAGE_ERROR,
                GTK_BUTTONS_OK,
                "Failed to open %s at %d baud:\n%s",
                device, baud, strerror(errno));
            gtk_dialog_run(GTK_DIALOG(dialog));
            gtk_widget_destroy(dialog);
        }
    }
}

/* ========================================================================
 * GTK UI Construction
 * ======================================================================== */

/*
 * Create a label with a specific CSS class for styling.
 */
/**
 * @brief Create a header label with bold styling.
 *
 * @param text Label text.
 * @return New GtkWidget label.
 */
static GtkWidget *make_header_label(const char *text)
{
    GtkWidget *label = gtk_label_new(NULL);
    char *markup = g_markup_printf_escaped(
        "<span font_weight='bold'>%s</span>", text);
    gtk_label_set_markup(GTK_LABEL(label), markup);
    g_free(markup);
    gtk_widget_set_halign(label, GTK_ALIGN_START);
    return label;
}

/**
 * @brief Create a field label with left alignment and margin.
 *
 * @param text Label text.
 * @return New GtkWidget label.
 */
static GtkWidget *make_field_label(const char *text)
{
    GtkWidget *label = gtk_label_new(text);
    gtk_widget_set_halign(label, GTK_ALIGN_START);
    gtk_widget_set_margin_start(label, 8);
    return label;
}

/**
 * @brief Create a value label with monospace font.
 *
 * @param text Label text.
 * @return New GtkWidget label.
 */
static GtkWidget *make_value_label(const char *text)
{
    GtkWidget *label = gtk_label_new(text);
    gtk_widget_set_halign(label, GTK_ALIGN_START);
    PangoAttrList *attrs = pango_attr_list_new();
    pango_attr_list_insert(attrs, pango_attr_family_new("Monospace"));
    gtk_label_set_attributes(GTK_LABEL(label), attrs);
    pango_attr_list_unref(attrs);
    return label;
}

/**
 * @brief Create a horizontal separator widget.
 *
 * @return New GtkWidget separator.
 */
static GtkWidget *make_separator(void)
{
    return gtk_separator_new(GTK_ORIENTATION_HORIZONTAL);
}

/**
 * @brief Build the main GTK UI for the application window.
 *
 * @param window The main application window.
 */
static void build_ui(GtkWidget *window)
{
    GtkWidget *main_box = gtk_box_new(GTK_ORIENTATION_VERTICAL, 4);
    gtk_container_set_border_width(GTK_CONTAINER(main_box), 12);

    /* The overlay lets the keypad float above the content */
    GtkWidget *overlay = gtk_overlay_new();
    gtk_container_add(GTK_CONTAINER(overlay), main_box);
    gtk_container_add(GTK_CONTAINER(window), overlay);
    keypad_init(GTK_OVERLAY(overlay));

    /* Finger-sized controls for the 800x480 touch screen */
    GtkCssProvider *css = gtk_css_provider_new();
    gtk_css_provider_load_from_data(css,
        ".conn-bar button, .conn-bar entry { min-height: 40px; }", -1, NULL);
    gtk_style_context_add_provider_for_screen(gdk_screen_get_default(),
        GTK_STYLE_PROVIDER(css), GTK_STYLE_PROVIDER_PRIORITY_APPLICATION);
    g_object_unref(css);

    /* Title */
    GtkWidget *title = gtk_label_new(NULL);
    gtk_label_set_markup(GTK_LABEL(title),
        "<span font='13' font_weight='bold'>"
        "GNSS Monitor — Dragino LoRa GPS HAT</span>");
    gtk_widget_set_margin_bottom(title, 4);
    gtk_box_pack_start(GTK_BOX(main_box), title, FALSE, FALSE, 0);

    gtk_box_pack_start(GTK_BOX(main_box), make_separator(), FALSE, FALSE, 2);

    /* Connection configuration bar */
    GtkWidget *conn_box = gtk_box_new(GTK_ORIENTATION_HORIZONTAL, 8);
    gtk_style_context_add_class(gtk_widget_get_style_context(conn_box), "conn-bar");
    gtk_widget_set_margin_top(conn_box, 2);
    gtk_widget_set_margin_bottom(conn_box, 2);
    gtk_box_pack_start(GTK_BOX(main_box), conn_box, FALSE, FALSE, 0);

    GtkWidget *lbl_dev = gtk_label_new("Device:");
    gtk_box_pack_start(GTK_BOX(conn_box), lbl_dev, FALSE, FALSE, 0);

    entry_device = gtk_entry_new();
    gtk_entry_set_text(GTK_ENTRY(entry_device), serial_device);
    gtk_entry_set_width_chars(GTK_ENTRY(entry_device), 16);
    keypad_attach(GTK_ENTRY(entry_device));
    gtk_box_pack_start(GTK_BOX(conn_box), entry_device, FALSE, FALSE, 0);

    GtkWidget *lbl_baud = gtk_label_new("Baud:");
    gtk_box_pack_start(GTK_BOX(conn_box), lbl_baud, FALSE, FALSE, 0);

    combo_baud = gtk_combo_box_text_new();
    int active_idx = 1;     /* default to 9600 */
    for (int i = 0; i < (int)(sizeof(baud_rates)/sizeof(baud_rates[0])); i++) {
        char buf[16];
        snprintf(buf, sizeof(buf), "%d", baud_rates[i]);
        gtk_combo_box_text_append_text(GTK_COMBO_BOX_TEXT(combo_baud), buf);
        if (baud_rates[i] == serial_baud) {
            active_idx = i;
        }
    }
    gtk_combo_box_set_active(GTK_COMBO_BOX(combo_baud), active_idx);
    gtk_box_pack_start(GTK_BOX(conn_box), combo_baud, FALSE, FALSE, 0);

    btn_connect = gtk_button_new_with_label("Connect");
    g_signal_connect(btn_connect, "clicked", G_CALLBACK(on_connect_clicked), window);
    gtk_box_pack_start(GTK_BOX(conn_box), btn_connect, FALSE, FALSE, 0);

    GtkWidget *btn_nmea = gtk_button_new_with_label("NMEA Data");
    g_signal_connect(btn_nmea, "clicked", G_CALLBACK(on_nmea_clicked), NULL);
    gtk_box_pack_end(GTK_BOX(conn_box), btn_nmea, FALSE, FALSE, 0);

    gtk_box_pack_start(GTK_BOX(main_box), make_separator(), FALSE, FALSE, 2);

    /* Fix status */
    lbl_fix_status = gtk_label_new(NULL);
    gtk_label_set_markup(GTK_LABEL(lbl_fix_status),
        "<span foreground='#cc0000' font_weight='bold' font='14'>"
        "○ No Fix</span>");
    gtk_widget_set_margin_top(lbl_fix_status, 4);
    gtk_widget_set_margin_bottom(lbl_fix_status, 4);
    gtk_box_pack_start(GTK_BOX(main_box), lbl_fix_status, FALSE, FALSE, 0);

    gtk_box_pack_start(GTK_BOX(main_box), make_separator(), FALSE, FALSE, 2);

    /* Position + Motion side by side */
    GtkWidget *grid1 = gtk_grid_new();
    gtk_grid_set_column_spacing(GTK_GRID(grid1), 24);
    gtk_grid_set_row_spacing(GTK_GRID(grid1), 4);
    gtk_box_pack_start(GTK_BOX(main_box), grid1, FALSE, FALSE, 4);

    /* Position column */
    gtk_grid_attach(GTK_GRID(grid1), make_header_label("Position"), 0, 0, 2, 1);

    gtk_grid_attach(GTK_GRID(grid1), make_field_label("Latitude:"), 0, 1, 1, 1);
    lbl_latitude = make_value_label("0.000000°");
    gtk_grid_attach(GTK_GRID(grid1), lbl_latitude, 1, 1, 1, 1);

    gtk_grid_attach(GTK_GRID(grid1), make_field_label("Longitude:"), 0, 2, 1, 1);
    lbl_longitude = make_value_label("0.000000°");
    gtk_grid_attach(GTK_GRID(grid1), lbl_longitude, 1, 2, 1, 1);

    gtk_grid_attach(GTK_GRID(grid1), make_field_label("Altitude:"), 0, 3, 1, 1);
    lbl_altitude = make_value_label("0.0 m");
    gtk_grid_attach(GTK_GRID(grid1), lbl_altitude, 1, 3, 1, 1);

    /* Motion column */
    gtk_grid_attach(GTK_GRID(grid1), make_header_label("Motion"), 3, 0, 2, 1);

    gtk_grid_attach(GTK_GRID(grid1), make_field_label("Speed:"), 3, 1, 1, 1);
    lbl_speed = make_value_label("0.0 km/h");
    gtk_grid_attach(GTK_GRID(grid1), lbl_speed, 4, 1, 1, 1);

    gtk_grid_attach(GTK_GRID(grid1), make_field_label("Heading:"), 3, 2, 1, 1);
    lbl_heading = make_value_label("0.0°");
    gtk_grid_attach(GTK_GRID(grid1), lbl_heading, 4, 2, 1, 1);

    /* Vertical separator between columns */
    GtkWidget *vsep1 = gtk_separator_new(GTK_ORIENTATION_VERTICAL);
    gtk_grid_attach(GTK_GRID(grid1), vsep1, 2, 0, 1, 4);

    /* Statistics column, beside the others so that everything fits 480 pixels */
    GtkWidget *vsep3 = gtk_separator_new(GTK_ORIENTATION_VERTICAL);
    gtk_grid_attach(GTK_GRID(grid1), vsep3, 5, 0, 1, 4);
    gtk_grid_attach(GTK_GRID(grid1), make_header_label("Statistics"), 6, 0, 4, 1);

    gtk_grid_attach(GTK_GRID(grid1), make_field_label("GGA msgs:"), 6, 1, 1, 1);
    lbl_gga_count = make_value_label("0");
    gtk_grid_attach(GTK_GRID(grid1), lbl_gga_count, 7, 1, 1, 1);

    gtk_grid_attach(GTK_GRID(grid1), make_field_label("RMC msgs:"), 8, 1, 1, 1);
    lbl_rmc_count = make_value_label("0");
    gtk_grid_attach(GTK_GRID(grid1), lbl_rmc_count, 9, 1, 1, 1);

    gtk_grid_attach(GTK_GRID(grid1), make_field_label("Valid:"), 6, 2, 1, 1);
    lbl_valid_count = make_value_label("0");
    gtk_grid_attach(GTK_GRID(grid1), lbl_valid_count, 7, 2, 1, 1);

    gtk_grid_attach(GTK_GRID(grid1), make_field_label("Invalid:"), 8, 2, 1, 1);
    lbl_invalid_count = make_value_label("0");
    gtk_grid_attach(GTK_GRID(grid1), lbl_invalid_count, 9, 2, 1, 1);

    gtk_box_pack_start(GTK_BOX(main_box), make_separator(), FALSE, FALSE, 2);

    /* Time/Date + Reception KPIs side by side */
    GtkWidget *grid2 = gtk_grid_new();
    gtk_grid_set_column_spacing(GTK_GRID(grid2), 24);
    gtk_grid_set_row_spacing(GTK_GRID(grid2), 4);
    gtk_box_pack_start(GTK_BOX(main_box), grid2, FALSE, FALSE, 4);

    /* Time/Date column */
    gtk_grid_attach(GTK_GRID(grid2), make_header_label("Time/Date"), 0, 0, 2, 1);

    gtk_grid_attach(GTK_GRID(grid2), make_field_label("UTC:"), 0, 1, 1, 1);
    lbl_utc = make_value_label("00:00:00");
    gtk_grid_attach(GTK_GRID(grid2), lbl_utc, 1, 1, 1, 1);

    gtk_grid_attach(GTK_GRID(grid2), make_field_label("Date:"), 0, 2, 1, 1);
    lbl_date = make_value_label("----/--/--");
    gtk_grid_attach(GTK_GRID(grid2), lbl_date, 1, 2, 1, 1);

    /* Reception KPIs column */
    gtk_grid_attach(GTK_GRID(grid2), make_header_label("Reception KPIs"), 3, 0, 2, 1);

    gtk_grid_attach(GTK_GRID(grid2), make_field_label("Satellites:"), 3, 1, 1, 1);
    lbl_satellites = make_value_label("0");
    gtk_grid_attach(GTK_GRID(grid2), lbl_satellites, 4, 1, 1, 1);

    gtk_grid_attach(GTK_GRID(grid2), make_field_label("HDOP:"), 3, 2, 1, 1);
    lbl_hdop = make_value_label("0.0 (Poor)");
    gtk_grid_attach(GTK_GRID(grid2), lbl_hdop, 4, 2, 1, 1);

    gtk_grid_attach(GTK_GRID(grid2), make_field_label("Fix type:"), 3, 3, 1, 1);
    lbl_fix_type = make_value_label("No fix");
    gtk_grid_attach(GTK_GRID(grid2), lbl_fix_type, 4, 3, 1, 1);

    /* Vertical separator between columns */
    GtkWidget *vsep2 = gtk_separator_new(GTK_ORIENTATION_VERTICAL);
    gtk_grid_attach(GTK_GRID(grid2), vsep2, 2, 0, 1, 4);
}

/* ========================================================================
 * Main
 * ======================================================================== */

/**
 * @brief Print usage information to stderr.
 *
 * @param prog Program name.
 */
static void usage(const char *prog)
{
    fprintf(stderr, "GNSS GUI Monitor for Dragino LoRa GPS HAT\n\n");
    fprintf(stderr, "Usage: %s [options]\n\n", prog);
    fprintf(stderr, "Options:\n");
    fprintf(stderr, "  -d, --device <dev>   Serial device (default: /dev/ttyAMA0)\n");
    fprintf(stderr, "  -b, --baud <rate>    Baud rate (default: 9600)\n");
    fprintf(stderr, "  -h, --help           Show this help\n");
}

/**
 * @brief Callback for main window destroy event. Cleans up and exits.
 *
 * @param widget The window widget.
 * @param data Unused.
 */
static void on_window_destroy(GtkWidget *widget, gpointer data)
{
    (void)widget;
    (void)data;
    serial_close();
    gtk_main_quit();
}

/**
 * @brief Main entry point for GNSS GUI Monitor.
 *
 * @param argc Argument count.
 * @param argv Argument vector.
 * @return Exit status code.
 */
int main(int argc, char *argv[])
{
    int opt;

    static struct option long_options[] = {
        {"device", required_argument, 0, 'd'},
        {"baud",   required_argument, 0, 'b'},
        {"help",   no_argument,       0, 'h'},
        {0, 0, 0, 0}
    };

    /* Parse command-line options before gtk_init so GTK doesn't consume them */
    while ((opt = getopt_long(argc, argv, "d:b:h", long_options, NULL)) != -1) {
        switch (opt) {
            case 'd':
                serial_device = optarg;
                break;
            case 'b':
                serial_baud = atoi(optarg);
                break;
            case 'h':
                usage(argv[0]);
                return 0;
            default:
                usage(argv[0]);
                return 1;
        }
    }

    /* Reset getopt for GTK */
    optind = 1;

    gtk_init(&argc, &argv);

    /* Create window */
    GtkWidget *window = gtk_window_new(GTK_WINDOW_TOPLEVEL);
    gtk_window_set_title(GTK_WINDOW(window), "GNSS Monitor");
    gtk_window_set_default_size(GTK_WINDOW(window), 450, 380);
    gtk_window_set_resizable(GTK_WINDOW(window), TRUE);
    g_signal_connect(window, "destroy", G_CALLBACK(on_window_destroy), NULL);

    /* Build UI */
    build_ui(window);

    /* Periodic UI refresh */
    g_timeout_add(500, update_ui, NULL);

    gtk_widget_show_all(window);
    gtk_main();

    return 0;
}
