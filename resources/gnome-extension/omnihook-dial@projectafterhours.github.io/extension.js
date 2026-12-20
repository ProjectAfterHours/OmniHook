// OmniHook Click to Dial: highlight a phone number in any app, press
// Super+Shift+P, and it opens in OmniHook's Dialer (as a tel: link). Nothing
// is dialled until you press Call there.
//
// Only GNOME Shell can read what's highlighted in another app on Wayland,
// which is why this is a Shell extension rather than part of OmniHook.
import Gio from 'gi://Gio';
import Meta from 'gi://Meta';
import Shell from 'gi://Shell';
import St from 'gi://St';

import {Extension} from 'resource:///org/gnome/shell/extensions/extension.js';
import * as Main from 'resource:///org/gnome/shell/ui/main.js';

// The first thing that looks like a phone number: an optional +, then
// digits with the usual separators, 7 to 15 digits in all.
const NUMBER = /\+?\d[\d\s().\-\/]{5,}\d/;

export function numberIn(text) {
    if (!text)
        return '';
    const m = text.match(NUMBER);
    if (!m)
        return '';
    if (/^\d{4}[-\/.]\d{1,2}[-\/.]\d{1,2}$/.test(m[0].trim()))
        return '';                                  // a date, not a number
    const plus = m[0].startsWith('+');
    const digits = m[0].replace(/\D/g, '');
    if (digits.length < 7 || digits.length > 15)
        return '';
    return (plus ? '+' : '') + digits;
}

export default class OmniHookDial extends Extension {
    enable() {
        this._settings = this.getSettings();
        Main.wm.addKeybinding('dial-selection', this._settings, Meta.KeyBindingFlags.NONE,
            Shell.ActionMode.NORMAL | Shell.ActionMode.OVERVIEW, () => this._dial());
    }

    disable() {
        Main.wm.removeKeybinding('dial-selection');
        this._settings = null;
    }

    _dial() {
        // What's highlighted first; what was copied if nothing is.
        const clip = St.Clipboard.get_default();
        clip.get_text(St.ClipboardType.PRIMARY, (_c, selected) => {
            const number = numberIn(selected);
            if (number) {
                this._open(number);
                return;
            }
            clip.get_text(St.ClipboardType.CLIPBOARD, (_c2, copied) => {
                const n = numberIn(copied);
                if (n)
                    this._open(n);
                else
                    Main.notify('OmniHook', 'Highlight a phone number first, then press Super+Shift+P.');
            });
        });
    }

    _open(number) {
        try {
            Gio.AppInfo.launch_default_for_uri(`tel:${number}`,
                global.create_app_launch_context(0, -1));
        } catch (e) {
            Main.notify('OmniHook', 'Couldn\u2019t open OmniHook for that number.');
            logError(e, 'OmniHook Click to Dial');
        }
    }
}
