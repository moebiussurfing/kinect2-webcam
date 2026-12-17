"""Preset storage and GTK panel regression tests. Never touches the real service/config."""
import importlib.machinery
import importlib.util
import os
from pathlib import Path
import tempfile
import unittest
import unittest.mock
from unittest.mock import patch

os.environ['KINECT_WEBCAM_APP_ID'] = 'local.manu.KinectWebcam.Tests'
source = os.environ.get('KINECT_GUI_SOURCE', str(Path(__file__).with_name('kinect-webcam-app')))
loader = importlib.machinery.SourceFileLoader('kinect_gui', source)
spec = importlib.util.spec_from_loader(loader.name, loader)
m = importlib.util.module_from_spec(spec)
loader.exec_module(m)


def fake_audio(**changes):
    """A Meet Mix system already routed for "mix" mode: default = Compartir, speakers pinned to hdmi."""
    state = {"ready": True, "source_name": "mic", "source_desc": "Desk mic", "sink_name": "compartir_meet",
             "sink_desc": "Compartir en Meet", "real_sink": "hdmi", "real_desc": "HDMI",
             "sink_ids": {"hdmi": 7, "bt": 8, "compartir_meet": 36},
             "ids": {"meet_mix": 44, "meet_mix_sink": 45, "compartir_meet": 36, "mic_to_meet_out": 47,
                     "share_to_meet_out": 51, "share_to_me_out": 53},
             "speakers_pin": "hdmi", "mic_percent": 100, "mic_muted": False, "share_percent": 100,
             "share_muted": False}
    state.update(changes)
    return state


def plain_audio(**changes):
    """The same system in its normal state: output on hdmi, nothing routed, share path muted."""
    base = {"sink_name": "hdmi", "sink_desc": "HDMI", "speakers_pin": None, "share_muted": True}
    return fake_audio(**{**base, **changes})


class AudioFunctionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.order = unittest.mock.Mock()
        for key, value in {'AUDIO_STATE_PATH': Path(self.tmp.name) / 'audio.json',
                           'audio_command': unittest.mock.Mock(side_effect=lambda *a: self.order.command(*a)),
                           'audio_metadata': unittest.mock.Mock(side_effect=lambda *a: self.order.metadata(*a))}.items():
            p = patch.object(m, key, value)
            p.start()
            self.addCleanup(p.stop)

    def reconcile(self, mode, state):
        with patch.object(m, 'read_audio_state', return_value=state):
            m.reconcile_audio(mode)

    def test_mix_pins_the_speakers_then_switches_the_default_then_unmutes(self):
        self.reconcile('mix', plain_audio())
        self.assertEqual(self.order.mock_calls, [
            unittest.mock.call.metadata('53', 'target.object', 'hdmi'),
            unittest.mock.call.metadata('0', 'default.audio.sink', '{"name": "compartir_meet"}', 'Spa:String:JSON'),
            unittest.mock.call.command('set-mute', '51', '0')])

    def test_mix_follows_the_output_selected_in_the_system(self):
        # The user picked Bluetooth: it is now the configured and active output, the pin still says hdmi.
        self.reconcile('mix', plain_audio(sink_name='bt', sink_desc='BT', real_sink='bt', real_desc='BT',
                                          speakers_pin='hdmi', share_muted=False))
        self.assertEqual(self.order.mock_calls[0], unittest.mock.call.metadata('53', 'target.object', 'bt'))
        self.assertEqual(self.order.mock_calls[1].args[2], '{"name": "compartir_meet"}')
        self.assertEqual(len(self.order.mock_calls), 2)

    def test_mic_mode_returns_the_default_to_the_real_output_and_releases_the_pin(self):
        self.reconcile('mic', fake_audio())
        self.assertEqual(self.order.mock_calls, [
            unittest.mock.call.metadata('0', 'default.audio.sink', '{"name": "hdmi"}', 'Spa:String:JSON'),
            unittest.mock.call.metadata('-d', '53', 'target.object'),
            unittest.mock.call.command('set-mute', '51', '1')])

    def test_reconcile_changes_nothing_when_already_in_sync(self):
        self.reconcile('mix', fake_audio())
        self.reconcile('mic', plain_audio())
        self.assertEqual(self.order.mock_calls, [])

    def test_in_sync_rules(self):
        self.assertTrue(m.audio_in_sync(fake_audio(), 'mix'))
        self.assertFalse(m.audio_in_sync(plain_audio(), 'mix'))
        self.assertFalse(m.audio_in_sync(fake_audio(speakers_pin=None), 'mix'))  # would feed itself: silent speakers
        self.assertFalse(m.audio_in_sync(fake_audio(share_muted=True), 'mix'))
        self.assertTrue(m.audio_in_sync(plain_audio(), 'mic'))
        self.assertFalse(m.audio_in_sync(fake_audio(), 'mic'))
        self.assertTrue(m.audio_in_sync({'ready': False}, 'mix'))
        self.assertTrue(m.audio_in_sync(fake_audio(real_sink=None, real_desc=None, sink_name='x'), 'mix'))

    def test_missing_meet_mix_or_real_output_changes_nothing(self):
        with self.assertRaises(ValueError):
            self.reconcile('mix', {'ready': False})
        with self.assertRaises(ValueError):
            self.reconcile('mix', plain_audio(real_sink=None, real_desc=None))
        self.assertEqual(self.order.mock_calls, [])

    def test_mode_defaults_to_mix_and_is_saved(self):
        self.assertEqual(m.read_audio_mode(), 'mix')
        m.save_audio_mode('mic')
        self.assertEqual(m.read_audio_mode(), 'mic')
        with self.assertRaises(ValueError):
            m.save_audio_mode('other')
        m.AUDIO_STATE_PATH.write_text('{"version": 1, "mode": "weird"}')
        self.assertEqual(m.read_audio_mode(), 'mix')
        m.AUDIO_STATE_PATH.write_text('not json')
        self.assertEqual(m.read_audio_mode(), 'mix')


class StorageTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / 'presets.json'
        self.patcher = patch.object(m, 'PRESETS_PATH', self.path)
        self.patcher.start()
        self.addCleanup(self.patcher.stop)
        self.cfg = {**m.DEFAULTS, **m.STRING_DEFAULTS}

    def test_round_trip_multiple_unicode_names(self):
        self.assertEqual(m.read_presets(), {})
        m.save_preset(' Día / cálido ', self.cfg)
        changed = {**self.cfg, 'look': 'noir', 'gamma': 1.7, 'lut_preset': 'golden_hour'}
        m.save_preset('Noche', changed)
        self.assertEqual(m.read_presets(), {'Día / cálido': self.cfg, 'Noche': changed})
        self.assertEqual(sorted(p.name for p in self.path.parent.iterdir()), ['presets.json'])

    def test_duplicate_and_bad_values_preserve_original(self):
        m.save_preset('Original', self.cfg)
        before = self.path.read_bytes()
        with self.assertRaises(ValueError):
            m.save_preset('Original', {**self.cfg, 'gamma': 2})
        for key, value in [('gamma', float('nan')), ('gain', 9), ('look', 'noir\ngain = 4'),
                           ('mirror', .5), ('exposure', 'oops')]:
            with self.subTest(key=key), self.assertRaises(ValueError):
                m.save_preset('Invalid', {**self.cfg, key: value})
        for name in (' ', 'x' * 81, 'line\nbreak'):
            with self.assertRaises(ValueError):
                m.save_preset(name, self.cfg)
        self.assertEqual(self.path.read_bytes(), before)

    def test_corrupt_file_is_not_overwritten(self):
        for raw in ('broken', '[]', '{"version": 2, "presets": {}}',
                    '{"version": 1, "presets": {"Incomplete": {}}}'):
            self.path.write_text(raw)
            with self.assertRaises(ValueError):
                m.save_preset('New', self.cfg)
            self.assertEqual(self.path.read_text(), raw)

    def test_twenty_distinct_valid_factory_presets(self):
        import json
        self.assertEqual(len(m.FACTORY_RECIPES), 20)
        self.assertEqual(len(m.FACTORY_PRESETS), 20)
        self.assertEqual(len({json.dumps(cfg, sort_keys=True) for cfg in m.FACTORY_PRESETS.values()}), 20)
        for name, cfg in m.FACTORY_PRESETS.items():
            with self.subTest(preset=name):
                self.assertEqual(m.validate_preset(cfg), cfg)
                self.assertIn(cfg['look'], dict(m.FALLBACK_LOOKS))
                self.assertIn(cfg['lut_preset'], ['none'] + list(dict(m.FALLBACK_LUTS)))
                self.assertEqual(cfg['lut'], '')
        self.assertFalse(self.path.exists())

    def test_delete_personal_preset_keeps_recoverable_backup(self):
        m.save_preset('Natural', self.cfg)
        m.save_preset('Keep', self.cfg)
        before = self.path.read_bytes()
        backup = m.delete_preset('Natural')
        self.assertEqual(backup.read_bytes(), before)
        self.assertEqual(m.read_presets(), {'Keep': self.cfg})
        self.assertIn('Natural', m.FACTORY_PRESETS)
        with self.assertRaises(ValueError):
            m.delete_preset('Missing')

    def test_delete_refuses_corrupt_personal_file(self):
        self.path.write_text('corrupt')
        with self.assertRaises(ValueError):
            m.delete_preset('Natural')
        self.assertEqual(self.path.read_text(), 'corrupt')

    def test_failed_delete_write_keeps_original_and_backup(self):
        m.save_preset('Keep', self.cfg)
        before = self.path.read_bytes()
        with patch.object(m, 'write_json_atomic', side_effect=OSError('disk error')):
            with self.assertRaises(OSError):
                m.delete_preset('Keep')
        self.assertEqual(self.path.read_bytes(), before)
        self.assertEqual(next(self.path.parent.glob('presets.json.bak-*')).read_bytes(), before)


class PanelTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        m.Gtk.init_check()
        if m.Gdk.Display.get_default() is None:
            raise unittest.SkipTest('A graphical session is required for panel tests')
        m.Adw.init()
        cls.app = m.App()
        cls.app.register(None)

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        for key, value in {
            'PRESETS_PATH': Path(self.tmp.name) / 'presets.json',
            'UI_SETTINGS_PATH': Path(self.tmp.name) / 'ui.json',
            'CONFIG_PATH': Path(self.tmp.name) / 'camera.conf',
            'service_active': lambda: False, 'service_enabled': lambda: False,
            'kinect_connected': lambda: True,
            'AUDIO_STATE_PATH': Path(self.tmp.name) / 'audio.json',
            'read_audio_state': lambda: fake_audio(),
            'audio_command': unittest.mock.Mock(),
            'audio_metadata': unittest.mock.Mock(),
            'list_looks': lambda: m.FALLBACK_LOOKS,
            'list_luts': lambda: m.FALLBACK_LUTS,
        }.items():
            p = patch.object(m, key, value)
            p.start()
            self.addCleanup(p.stop)
        p = patch.object(m, 'systemctl')
        self.ctl = p.start()
        self.addCleanup(p.stop)
        p = patch.object(m, 'Preview')
        p.start()
        self.addCleanup(p.stop)
        scheme = m.Adw.StyleManager.get_default().get_color_scheme()
        self.addCleanup(m.Adw.StyleManager.get_default().set_color_scheme, scheme)
        self.win = m.Window(self.app)
        self.addCleanup(self.cleanup_window)

    def visible_dialog(self):
        """The open dialog. A fixed-size (not resizable) window gets floating dialog windows from libadwaita
        instead of in-window ones, so look in both places."""
        dialog = self.win.get_visible_dialog()
        if dialog is not None:
            return dialog
        for top in m.Gtk.Window.list_toplevels():
            if top.get_transient_for() is self.win and isinstance(top.get_first_child(), m.Adw.AlertDialog):
                return top.get_first_child()
        return None

    def cleanup_window(self):
        self.win.on_close()
        self.win.destroy()

    def test_initial_groups_and_no_config_write(self):
        self.assertEqual([e.get_expanded() for e in self.win.group_expanders], [True, False, True, False, False, False])
        self.assertFalse(m.CONFIG_PATH.exists())
        self.ctl.assert_not_called()
        for expander in self.win.group_expanders:
            expander.set_expanded(not expander.get_expanded())
        self.assertEqual([e.get_expanded() for e in self.win.group_expanders], [False, True, False, True, True, True])

    def test_open_starts_camera_but_does_not_enable_login(self):
        with patch.object(self.win, '_run_async') as run:
            self.app.do_activate()
            run.assert_called_once_with('start', m.SERVICE)
        with patch.object(self.win, '_run_async') as run, patch.object(m, 'service_active', return_value=True):
            self.app.do_activate()
            run.assert_not_called()
        self.assertFalse(self.win.login_row.get_active())

    def test_save_dialog_and_load_full_settings_once(self):
        w = self.win
        w.gamma_row.set_value(1.8)
        w.look_row.set_selected(3)
        w.manual_row.set_active(True)
        w.ms_row.set_value(35)
        w.on_save_preset(None)
        dialog = self.visible_dialog()
        self.assertIsNotNone(dialog)
        dialog.get_extra_child().set_text('Studio cálido')
        dialog.emit('response', 'save')
        dialog.close()
        saved = m.read_presets()['Studio cálido']
        self.assertEqual(saved['gamma'], 1.8)
        self.assertEqual(saved['look'], 'bw')
        self.assertEqual(saved['exposure_ms'], 35)
        w.gamma_row.set_value(.5)
        w.look_row.set_selected(0)
        w.preset_row.set_selected(0)
        w.preset_row.set_selected(w._preset_entries.index(('user', 'Studio cálido')))
        self.assertEqual(w._collect(), saved)
        self.assertEqual(w._apply_source, 0)
        self.assertEqual(m.read_config(), saved)
        self.ctl.assert_called_once_with('kill', '-s', 'HUP', m.SERVICE)

    def test_invalid_or_missing_lut_does_not_change_config(self):
        cfg = {**m.DEFAULTS, **m.STRING_DEFAULTS, 'lut_preset': 'file', 'lut': '/missing/cube.file'}
        m.save_preset('Missing LUT', cfg)
        self.win._reload_presets('Missing LUT')
        self.win.on_load_preset(None)
        self.assertFalse(m.CONFIG_PATH.exists())
        m.PRESETS_PATH.write_text('corrupt')
        self.win.on_load_preset(None)
        self.assertFalse(m.CONFIG_PATH.exists())
        self.ctl.assert_not_called()

    def test_card_headers_spacing_and_no_importer(self):
        for section in self.win.group_expanders:
            self.assertIsInstance(section, m.ControlSection)
            self.assertGreaterEqual(section.body.get_margin_top(), 18)
            self.assertGreaterEqual(section.body.get_margin_end(), 20)
            self.assertIsInstance(section.badge, m.Gtk.CenterBox)
            self.assertEqual(section.sign.get_icon_name(), 'list-remove-symbolic' if section.get_expanded() else 'list-add-symbolic')
            before = section.get_expanded()
            section.toggle.emit('clicked')
            self.assertNotEqual(section.get_expanded(), before)
        self.assertNotIn('file', dict(self.win._luts))
        self.assertFalse(hasattr(self.win, 'on_choose_lut'))
        self.assertFalse(hasattr(self.win, 'lut_row'))

    def test_select_autoloads_every_factory_preset_once(self):
        self.assertEqual(len(self.win._preset_entries), 21)
        for index, (name, cfg) in enumerate(m.FACTORY_PRESETS.items(), 1):
            with self.subTest(preset=name):
                with patch.object(m, 'write_config', wraps=m.write_config) as writer:
                    self.win.preset_row.set_selected(index)
                    writer.assert_called_once_with(cfg)
                self.assertEqual(self.win._collect(), cfg)
                self.assertEqual(m.read_config(), cfg)
                self.assertEqual(self.win._apply_source, 0)
        self.assertFalse(m.PRESETS_PATH.exists())
        self.assertEqual(self.ctl.call_count, 20)

    def test_factory_presets_available_if_personal_file_is_corrupt(self):
        m.PRESETS_PATH.write_text('corrupt')
        self.win._reload_presets()
        self.win.preset_row.set_selected(1)
        self.assertEqual(m.read_config(), m.FACTORY_PRESETS['Natural'])
        self.assertEqual(m.PRESETS_PATH.read_text(), 'corrupt')

    def test_personal_name_can_match_factory_without_overwriting_it(self):
        changed = {**m.DEFAULTS, **m.STRING_DEFAULTS, 'gamma': 1.7}
        m.save_preset('Natural', changed)
        self.win._reload_presets('Natural')
        self.win.preset_row.set_selected(0)
        self.win.preset_row.set_selected(self.win._preset_entries.index(('user', 'Natural')))
        self.assertEqual(m.read_config(), changed)
        self.assertEqual(m.FACTORY_PRESETS['Natural']['gamma'], 1.0)
        self.win.preset_row.set_selected(1)
        self.assertEqual(m.read_config()['gamma'], 1.0)

    def test_refreshing_dropdown_never_applies_a_preset(self):
        changed = {**m.DEFAULTS, **m.STRING_DEFAULTS, 'gamma': 1.7}
        m.save_preset('Studio', changed)
        with patch.object(m, 'write_config', wraps=m.write_config) as writer:
            self.win._reload_presets('Studio')
            writer.assert_not_called()
            self.win.preset_row.set_selected(0)
            writer.assert_not_called()
            self.win.preset_row.set_selected(self.win._preset_entries.index(('user', 'Studio')))
            writer.assert_called_once_with(changed)
        self.assertFalse(hasattr(self.win, 'load_preset_button'))
        action = self.win.group_expanders[2].toggle.get_parent().get_last_child()
        self.assertEqual(action.get_label(), 'Guardar')

    def test_rendered_badges_are_centered_and_controls_have_right_inset(self):
        self.win.present()
        loop = m.GLib.MainLoop()
        m.GLib.timeout_add(300, lambda: (loop.quit(), False)[-1])
        loop.run()
        for section in self.win.group_expanders:
            with self.subTest(section=section.toggle.get_tooltip_text()):
                badge = section.badge
                self.assertEqual((badge.get_width(), badge.get_height()), (36, 36))
                ok, bounds = section.badge_icon.compute_bounds(badge)
                self.assertTrue(ok)
                self.assertAlmostEqual(bounds.get_x() + bounds.get_width()/2, badge.get_width()/2, delta=1)
                self.assertAlmostEqual(bounds.get_y() + bounds.get_height()/2, badge.get_height()/2, delta=1)
                ok, bounds = section.sign.compute_bounds(section)
                self.assertTrue(ok)
                self.assertGreaterEqual(section.get_width() - bounds.get_x() - bounds.get_width(), 20)
        previous, following = self.win.previous_preset_button, self.win.next_preset_button
        self.assertEqual((previous.get_width(), previous.get_height()), (following.get_width(), following.get_height()))
        self.assertGreaterEqual(previous.get_width(), 36)
        ok, left = previous.compute_bounds(self.win.preset_navigation)
        self.assertTrue(ok)
        ok, right = following.compute_bounds(self.win.preset_navigation)
        self.assertTrue(ok)
        self.assertGreaterEqual(right.get_x() - left.get_x() - left.get_width(), 6)


    def test_preset_arrows_browse_forward_and_back_without_wrapping(self):
        w = self.win
        self.assertFalse(w.previous_preset_button.get_sensitive())
        self.assertTrue(w.next_preset_button.get_sensitive())
        for index, cfg in enumerate(m.FACTORY_PRESETS.values(), 1):
            with patch.object(m, 'write_config', wraps=m.write_config) as writer:
                w.next_preset_button.emit('clicked')
                writer.assert_called_once_with(cfg)
            self.assertEqual(w.preset_row.get_selected(), index)
        self.assertFalse(w.next_preset_button.get_sensitive())
        with patch.object(m, 'write_config') as writer:
            w.next_preset_button.emit('clicked')
            writer.assert_not_called()
        for index in range(19, 0, -1):
            w.previous_preset_button.emit('clicked')
            self.assertEqual(w.preset_row.get_selected(), index)
        self.assertFalse(w.previous_preset_button.get_sensitive())
        with patch.object(m, 'write_config') as writer:
            w.previous_preset_button.emit('clicked')
            writer.assert_not_called()
        self.assertEqual(self.ctl.call_count, 39)

    def test_arrows_include_saved_presets_and_refresh_their_state(self):
        w = self.win
        cfg = {**m.DEFAULTS, **m.STRING_DEFAULTS, 'gamma': 1.7}
        m.save_preset('Studio', cfg)
        w._reload_presets()
        w.preset_row.set_selected(20)
        self.assertTrue(w.next_preset_button.get_sensitive())
        w.next_preset_button.emit('clicked')
        self.assertEqual(w._collect(), cfg)
        self.assertFalse(w.next_preset_button.get_sensitive())
        w.previous_preset_button.emit('clicked')
        self.assertEqual(w._collect(), m.FACTORY_PRESETS['Luz de luna'])

    def test_delete_requires_confirmation_and_cancel_preserves_data(self):
        w = self.win
        m.save_preset('Studio', {**m.DEFAULTS, **m.STRING_DEFAULTS})
        w._reload_presets('Studio')
        before = m.PRESETS_PATH.read_bytes()
        self.assertTrue(w.delete_preset_button.get_sensitive())
        w.delete_preset_button.emit('clicked')
        dialog = self.visible_dialog()
        self.assertIsNotNone(dialog)
        self.assertEqual(dialog.get_default_response(), 'cancel')
        self.assertEqual(m.PRESETS_PATH.read_bytes(), before)
        dialog.emit('response', 'cancel')
        dialog.close()
        self.assertEqual(m.PRESETS_PATH.read_bytes(), before)
        self.assertFalse(m.CONFIG_PATH.exists())
        self.ctl.assert_not_called()

    def test_confirm_delete_keeps_other_presets_and_current_image(self):
        w = self.win
        cfg = {**m.DEFAULTS, **m.STRING_DEFAULTS, 'gamma': 1.7}
        m.save_preset('Delete', cfg)
        m.save_preset('Keep', cfg)
        w._reload_presets()
        w.preset_row.set_selected(w._preset_entries.index(('user', 'Delete')))
        before = m.CONFIG_PATH.read_bytes()
        self.ctl.reset_mock()
        w.delete_preset_button.emit('clicked')
        dialog = self.visible_dialog()
        dialog.emit('response', 'delete')
        dialog.close()
        self.assertEqual(m.read_presets(), {'Keep': cfg})
        self.assertEqual(m.CONFIG_PATH.read_bytes(), before)
        self.assertEqual(w._collect(), cfg)
        self.assertEqual(w.preset_row.get_selected(), 0)
        self.assertFalse(w.delete_preset_button.get_sensitive())
        self.assertTrue(list(m.PRESETS_PATH.parent.glob('presets.json.bak-*')))
        self.ctl.assert_not_called()

    def test_factory_delete_is_disabled_and_handler_cannot_delete_it(self):
        w = self.win
        w.preset_row.set_selected(1)
        self.assertFalse(w.delete_preset_button.get_sensitive())
        w.on_delete_preset(None)
        self.assertIsNone(self.visible_dialog())
        self.assertIn('Natural', m.FACTORY_PRESETS)
        self.assertFalse(m.PRESETS_PATH.exists())

    def test_theme_toggle_roundtrip_and_window_restore(self):
        w = self.win
        for dark, name in ((True, 'dark'), (False, 'light')):
            w.theme_button.set_active(not dark)
            w.theme_button.set_active(dark)
            self.assertEqual(m.Adw.StyleManager.get_default().get_dark(), dark)
            self.assertEqual(m.read_ui_settings(), {'theme': name})
            self.assertEqual(w.theme_label.get_label(), 'Noche' if dark else 'Día')
        restored = m.Window(self.app)
        try:
            self.assertFalse(restored.theme_button.get_active())
        finally:
            restored.on_close()
            restored.destroy()
        self.assertFalse(m.CONFIG_PATH.exists())
        self.assertFalse(m.PRESETS_PATH.exists())
        self.ctl.assert_not_called()

    def test_theme_manager_sync_does_not_write_preferences(self):
        manager = m.Adw.StyleManager.get_default()
        manager.set_color_scheme(m.Adw.ColorScheme.FORCE_LIGHT)
        self.assertFalse(self.win.theme_button.get_active())
        manager.set_color_scheme(m.Adw.ColorScheme.FORCE_DARK)
        self.assertTrue(self.win.theme_button.get_active())
        self.assertFalse(m.UI_SETTINGS_PATH.exists())
        self.assertFalse(m.CONFIG_PATH.exists())

    def test_invalid_theme_settings_are_safe_to_read(self):
        for raw in ('corrupt', '[]', '{"version":1,"theme":"invalid"}'):
            m.UI_SETTINGS_PATH.write_text(raw)
            self.assertEqual(m.read_ui_settings(), {})
            self.assertEqual(m.UI_SETTINGS_PATH.read_text(), raw)

    def test_audio_section_sits_below_webcam_and_starts_collapsed(self):
        titles = [s.toggle.get_child().get_first_child().get_next_sibling().get_first_child().get_label()
                  for s in self.win.group_expanders]
        self.assertEqual(titles, ['Webcam', 'Audio', 'Estilo', 'LUT de color', 'Imagen', 'Cámara'])
        self.assertFalse(self.win.audio_section.get_expanded())
        m.audio_command.assert_not_called()  # building the window never touches the audio
        m.audio_metadata.assert_not_called()

    def test_mic_plus_system_is_the_default_mode(self):
        self.assertEqual(self.win._audio_mode, 'mix')
        self.assertEqual(self.win.audio_mode_row.get_selected(), 1)

    def test_state_already_routed_starts_no_background_work(self):
        with patch.object(self.win, '_reconcile_async') as route:
            self.win._apply_audio_state(fake_audio())
        route.assert_not_called()
        self.assertTrue(self.win.system_level_row.get_sensitive())

    def test_out_of_sync_state_is_routed_automatically_in_mix_mode(self):
        with patch.object(self.win, '_reconcile_async') as route:
            self.win._apply_audio_state(plain_audio())  # e.g. the panel was just opened
            self.win._apply_audio_state(plain_audio(sink_name='bt', real_sink='bt', real_desc='BT'))  # new output chosen
        self.assertEqual(route.call_count, 2)

    def test_reconcile_runs_the_audio_once_and_cools_down_after_a_failure(self):
        self.win._audio_retry_after = 0
        with patch.object(m, 'reconcile_audio', side_effect=ValueError('boom')) as work, \
                patch.object(m.threading, 'Thread') as thread:
            self.win._reconcile_async()
            self.win._reconcile_async()  # already running: ignored
            self.assertEqual(thread.call_count, 1)
            thread.call_args.kwargs['target']()  # run the worker inline
        work.assert_called_once_with('mix')
        self.win._audio_reconciling = False
        self.win._audio_failed('boom')
        with patch.object(m.threading, 'Thread') as thread:
            self.win._reconcile_async()  # inside the 30 s cooldown
        thread.assert_not_called()

    def test_mode_switch_saves_the_choice_and_routes_back_to_normal(self):
        self.win._apply_audio_state(fake_audio())
        with patch.object(self.win, '_audio_do') as run:
            self.win.audio_mode_row.set_selected(0)
        self.assertEqual(m.read_audio_mode(), 'mic')
        self.assertEqual(self.win._audio_mode, 'mic')
        self.assertFalse(self.win.system_level_row.get_sensitive())
        work, hint = run.call_args.args
        self.assertIn('normalidad', hint)
        with patch.object(m, 'read_audio_state', return_value=fake_audio()):
            work()
        m.audio_metadata.assert_any_call('0', 'default.audio.sink', '{"name": "hdmi"}', 'Spa:String:JSON')

    def test_switching_to_mix_warns_about_meet_speakers(self):
        self.win._audio_mode = 'mic'
        m.save_audio_mode('mic')
        self.win._apply_audio_state(plain_audio())
        with patch.object(self.win, '_audio_do') as run:
            self.win.audio_mode_row.set_selected(1)
        self.assertEqual(m.read_audio_mode(), 'mix')
        self.assertIn('altavoces', run.call_args.args[1])

    def test_output_row_names_the_real_device_and_warns_about_echo_in_mix_mode(self):
        self.win._apply_audio_state(fake_audio(real_desc='Behringer UMC202HD'))
        text = self.win.audio_out_row.get_subtitle()
        self.assertIn('Behringer UMC202HD', text)
        self.assertIn('altavoces', text)
        self.assertTrue(self.win.audio_out_icon.get_visible())
        self.win._audio_mode = 'mic'
        self.win._apply_audio_state(plain_audio())
        self.assertIn('normalidad en «HDMI»', self.win.audio_out_row.get_subtitle())
        self.assertFalse(self.win.audio_out_icon.get_visible())

    def test_applying_state_never_writes_back_to_audio(self):
        self.win._apply_audio_state(fake_audio(mic_muted=True, mic_percent=60))
        self.assertFalse(self.win.mic_on_row.get_active())
        self.assertEqual(self.win.mic_level_row.get_value(), 60)
        self.assertEqual(self.win._audio_volume_sources, {})
        m.audio_command.assert_not_called()
        m.audio_metadata.assert_not_called()

    def test_mic_level_is_sent_after_a_pause_and_flushes_on_close(self):
        self.win._apply_audio_state(fake_audio())
        with patch.object(self.win, '_audio_do') as run:
            self.win.mic_level_row.set_value(80)
            self.assertIn('mic_to_meet_out', self.win._audio_volume_sources)
            run.assert_not_called()
            self.win.on_close()  # a pending timer must be removed, not left behind
        self.assertEqual(self.win._audio_volume_sources, {})

    def test_missing_meet_mix_disables_the_controls_and_explains(self):
        with patch.object(self.win, '_reconcile_async') as route:
            self.win._apply_audio_state({"ready": False})
        route.assert_not_called()
        for row in (self.win.audio_mode_row, self.win.mic_on_row, self.win.mic_level_row, self.win.system_level_row):
            self.assertFalse(row.get_sensitive())
        self.assertIn('No se encuentra', self.win.audio_mode_row.get_subtitle())

    def test_interface_is_in_spanish(self):
        for item_id, _label in m.FALLBACK_LOOKS:
            self.assertIn(item_id, m.LOOK_NAMES, item_id)  # a missing id would show the English binary label
        for item_id, _label in m.FALLBACK_LUTS:
            self.assertIn(item_id, m.LUT_NAMES, item_id)
        self.assertEqual(dict(m.localized([('none', 'Natural'), ('new_one', 'Brand New')], m.LOOK_NAMES))['new_one'], 'Brand New')
        self.assertEqual(self.win.preset_row.get_model().get_string(0), 'Elige un preset…')
        self.assertEqual(self.win.audio_mode_row.get_model().get_string(1), 'Micro + sistema')
        self.assertEqual(self.win.look_row.get_model().get_string(1), 'Polaroid')
        self.assertEqual(self.win.lut_combo.get_model().get_string(0), 'Ninguno')

    def test_audio_help_is_short_and_covers_the_essentials(self):
        with patch.object(m.Adw, 'AlertDialog') as dialog:
            self.win.on_audio_help(None)
        body = dialog.call_args.kwargs['body']
        self.assertLess(len(body), 700)  # it used to be a wall of text
        for needle in ('Meet Mix', 'Micro + sistema', 'Solo micro', 'Predeterminado'):
            self.assertIn(needle, body)

    def test_default_microphone_loop_is_called_out(self):
        self.win._apply_audio_state(fake_audio(source_name='meet_mix', source_desc='Meet Mix'))
        self.assertIn('bucle', self.win.audio_mic_row.get_subtitle())

    def test_window_has_a_fixed_size_so_tiling_cannot_rescale_it(self):
        self.assertFalse(self.win.get_resizable())
        self.assertEqual(tuple(self.win.get_default_size()), m.fixed_window_size(self.win.get_display()))
        self.assertEqual(m.fixed_window_size(self.win.get_display())[0], 1040)

    def test_fixed_height_never_exceeds_the_shortest_monitor(self):
        def display(*heights):
            geometry = [unittest.mock.Mock(**{'get_geometry.return_value.height': h}) for h in heights]
            monitors = unittest.mock.Mock(**{'get_n_items.return_value': len(geometry),
                                             'get_item.side_effect': lambda i: geometry[i]})
            return unittest.mock.Mock(**{'get_monitors.return_value': monitors})
        self.assertEqual(m.fixed_window_size(display(1728, 1920)), (1040, 1120))  # roomy: the full height
        self.assertEqual(m.fixed_window_size(display(1728, 1080, 1920)), (1040, 980))  # a 1080p monitor limits it
        self.assertEqual(m.fixed_window_size(display(600)), (1040, 700))  # never absurdly small
        self.assertEqual(m.fixed_window_size(display()), (1040, 1120))  # no monitor info: the default

    def test_close_flushes_pending_settings(self):
        self.win.gamma_row.set_value(1.6)
        self.assertNotEqual(self.win._apply_source, 0)
        self.win.on_close()
        self.assertEqual(m.read_config()['gamma'], 1.6)
        # Cleanup must not remove a timer twice.
        self.win._refresh_source = 0


if __name__ == '__main__':
    unittest.main(verbosity=2)
