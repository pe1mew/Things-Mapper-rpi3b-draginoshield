// SPDX-License-Identifier: GPL-3.0-only
// Additional permission: see license.md (GPLv3 section 7)
/**
 * @file keypad.h
 * @brief Small movable on-screen keypad for GTK3 touch interfaces.
 *
 * The keypad floats over the application's own content in a GtkOverlay, so it
 * needs no separate keyboard program and works in a kiosk session. It appears
 * when an attached entry is tapped and is dragged by its title bar.
 */

#ifndef KEYPAD_H
#define KEYPAD_H

#include <gtk/gtk.h>

/**
 * @brief Create the (hidden) keypad on top of an overlay. Call once.
 *
 * @param overlay Overlay that holds the application content. Must already be
 *                inside its window.
 */
void keypad_init(GtkOverlay *overlay);

/**
 * @brief Show the keypad whenever this entry is tapped.
 *
 * @param entry Entry that receives the typed text. Must stay alive as long as
 *              the overlay and be inside it.
 */
void keypad_attach(GtkEntry *entry);

/**
 * @brief Hide the keypad.
 */
void keypad_hide(void);

#endif
