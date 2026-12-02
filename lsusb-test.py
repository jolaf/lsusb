#!/usr/bin/env python3
# ruff: noqa: PT009, PT027, TC003
"""Unit test suite for `lsusb`."""

from collections.abc import Iterable, Iterator, Mapping
from contextlib import contextmanager
from importlib.machinery import SourceFileLoader
from importlib.util import module_from_spec, spec_from_file_location
from io import StringIO
from json import dumps as jsonDumps
from pathlib import Path
from re import compile as reCompile
from subprocess import SubprocessError
from types import ModuleType
from typing import Any
from unittest import main as unittestMain, TestCase
from unittest.mock import patch

# Adjust if `lsusb` lives in a different folder (e.g., Path.home() / 'bin' / 'lsusb')
LSUSB_PATH = Path(__file__).with_name('lsusb.py')

ANSI_ESCAPE_RE = reCompile(r'\x1b\[[0-9;]*m')

SAMPLE_USB_IDS = """\
# Comment line to ignore

0451  Texas Instruments, Inc.
\t8140  TUSB8041 3.0 Hub
\t8142  TUSB8041 2.0 Hub
\t\t00  Sub-interface should be ignored

046d  Logitech, Inc.
\tc52b  Unifying Receiver
\tc626  SpaceNavigator 3D Mouse
\t9999  Generic USB Mouse

C 00  (Defined at Interface level)
\t00  Unused
"""

def stripAnsi(text: str) -> str:
    return ANSI_ESCAPE_RE.sub('', text)

def loadLsusbModule() -> ModuleType:
    if not LSUSB_PATH.is_file():
        raise FileNotFoundError(f'Cannot find lsusb script at {LSUSB_PATH}')

    loader = SourceFileLoader('lsusb_under_test', str(LSUSB_PATH))

    if (spec := spec_from_file_location('lsusb_under_test', LSUSB_PATH)) is None or spec.loader is None:
        raise RuntimeError('Failed to create module spec for lsusb')

    module = module_from_spec(spec)
    # Prevent reading real filesystem usb.ids during module import
    with patch.object(Path, 'open', side_effect = FileNotFoundError('mocked')):
        loader.exec_module(module)
    return module

lsusb = loadLsusbModule()

@contextmanager
def mockUsbDb() -> Iterator[Any]:
    with patch.object(lsusb.UsbDb, 'db', {}):
        with patch.object(Path, 'open', return_value = StringIO(SAMPLE_USB_IDS)):
            db = lsusb.UsbDb()
        with patch.object(lsusb, 'USB_DB', db):
            yield db


class TestHelpers(TestCase):
    def test_commonPrefixLength(self) -> None:
        self.assertEqual(lsusb.commonPrefixLength(), 0)
        self.assertEqual(lsusb.commonPrefixLength('Samsung Hub'), 11)
        self.assertEqual(lsusb.commonPrefixLength('Samsung USB 3.0 Hub', 'Samsung USB 2.0 Hub'), 12)
        self.assertEqual(lsusb.commonPrefixLength('Apple', 'Logitech'), 0)
        self.assertEqual(lsusb.commonPrefixLength('ABC', 'ABCDEF', 'AB'), 2)

    def test_anyWordIn(self) -> None:
        self.assertTrue(lsusb.anyWordIn('WAVLINK USB 3.0 Hub', 'hub'))
        self.assertTrue(lsusb.anyWordIn('WWPass Key', 'key'))
        self.assertTrue(lsusb.anyWordIn('Logitech BRIO 95', 'camera', 'brio'))
        self.assertFalse(lsusb.anyWordIn('Apple Keyboard', 'key'))
        self.assertFalse(lsusb.anyWordIn('GitHub Controller', 'hub'))
        self.assertFalse(lsusb.anyWordIn('', 'hub'))

class TestUsbDb(TestCase):
    def test_init_missing_db_warns_gracefully(self) -> None:
        with (
            patch.object(lsusb.UsbDb, 'db', {}),
            patch.object(Path, 'open', side_effect = FileNotFoundError('no such file')),
            patch('sys.stdout', new_callable = StringIO) as fake_out,
        ):
            db = lsusb.UsbDb()
        self.assertIn('WARNING! USB ID database file not found', fake_out.getvalue())
        self.assertEqual(db.getVendorName('0451'), 'Unnamed Vendor')

    def test_getVendorName(self) -> None:
        with mockUsbDb() as db:
            self.assertEqual(db.getVendorName(None, 'Apple Host'), 'Apple Host')
            self.assertEqual(db.getVendorName(None), 'Unknown Vendor')

            with patch.object(db, 'CUSTOM_VENDORS', {'0451': 'Custom TI Override'}):
                self.assertEqual(db.getVendorName('0451', 'Firmware TI'), 'Custom TI Override')

            self.assertEqual(db.getVendorName('0451', 'Firmware TI'), 'Firmware TI')
            self.assertEqual(db.getVendorName('0451'), 'Texas Instruments, Inc.')
            self.assertEqual(db.getVendorName('c 00'), 'Unnamed Vendor')
            self.assertEqual(db.getVendorName('9999'), 'Unnamed Vendor')

    def test_getProductName(self) -> None:
        with mockUsbDb() as db:
            self.assertEqual(db.getProductName('21bb', '0002'), 'WWPass Key')
            self.assertEqual(db.getProductName(None, None, 'Root Hub Simulation'), 'Root Hub Simulation')

            with patch.object(db, 'CUSTOM_NAMES', {'0451:8140': 'Inherited Parent Hub'}):
                self.assertEqual(
                    db.getProductName('0451', None, 'Child Device', parentVendorID = '0451', parentProductID = '8140'),
                    'Inherited Parent Hub',
                )
                self.assertEqual(
                    db.getProductName('0451', None, 'Child Device', parentVendorID = '046d', parentProductID = '8140'),
                    'Child Device',
                )

            self.assertEqual(db.getProductName('046d', '9999'), 'Generic USB Mouse')
            self.assertEqual(db.getProductName('9999', '8888', 'Custom Gadget'), 'Custom Gadget')
            self.assertEqual(db.getProductName('9999', '8888'), 'Unnamed Device')

    def test_getIcon(self) -> None:
        with mockUsbDb() as db:
            self.assertEqual(db.getIcon('Logitech BRIO 95 Video Camera'), '📹 ')
            self.assertEqual(db.getIcon('NICEHCK NK1 USB-C DAC'), '🎧 ')
            self.assertEqual(db.getIcon('WWPass Key'), '🔐 ')
            self.assertEqual(db.getIcon('HDD 2.5" Seagate Basic'), '💽 ')
            self.assertEqual(db.getIcon('WAVLINK USB 3.0 Hub'), '🔀 ')
            self.assertEqual(db.getIcon('Unknown Gadget'), '🔹 ')

            self.assertEqual(db.getIcon('Apple Keyboard'), '⌨️  ')
            self.assertEqual(db.getIcon('WAVLINK Billboard Controller'), '⚙️  ')
            self.assertEqual(db.getIcon('Apple Cinema Display 20"'), '🖥️  ')
            self.assertEqual(db.getIcon('3Dconnexion SpaceNavigator'), '🕹️  ')


class TestExtractorsAndRanking(TestCase):
    def test_cleanHex(self) -> None:
        self.assertIsNone(lsusb.cleanHex(None))
        self.assertIsNone(lsusb.cleanHex(True))
        self.assertIsNone(lsusb.cleanHex(-1))
        self.assertIsNone(lsusb.cleanHex(''))
        self.assertIsNone(lsusb.cleanHex('   '))
        self.assertIsNone(lsusb.cleanHex('0xZZZZ'))
        self.assertIsNone(lsusb.cleanHex('deadbeef'))
        self.assertIsNone(lsusb.cleanHex('²'))

        self.assertEqual(lsusb.cleanHex(0), '0000')
        self.assertEqual(lsusb.cleanHex(0x046d), '046d')
        self.assertEqual(lsusb.cleanHex(0x12345), '2345')
        self.assertEqual(lsusb.cleanHex(1133), '046d')
        self.assertEqual(lsusb.cleanHex('apple_vendor_id'), '05ac')
        self.assertEqual(lsusb.cleanHex('0x05ac (Apple Inc.)'), '05ac')
        self.assertEqual(lsusb.cleanHex('0x5ac'), '05ac')
        self.assertEqual(lsusb.cleanHex('24.11'), '2411')
        self.assertEqual(lsusb.cleanHex('1.02'), '0102')
        self.assertEqual(lsusb.cleanHex('12.34.56'), '3456')
        self.assertEqual(lsusb.cleanHex('c52b'), 'c52b')
        self.assertEqual(lsusb.cleanHex('5ac'), '05ac')

    def test_findID(self) -> None:
        item = {
            '_items': [{'vendor_id': '0x9999'}],
            'vendor_version': '0x1111',
            'vendor_id': '0x046d (Logitech Inc.)',
            'product_id': '0xc52b',
        }
        self.assertEqual(lsusb.findID(item, 'vendor'), '046d')
        self.assertEqual(lsusb.findID(item, 'product'), 'c52b')
        self.assertIsNone(lsusb.findID({}, 'vendor'))

    def test_findVersion(self) -> None:
        self.assertEqual(lsusb.findVersion({'_items': [{'device_version': '99.99'}], 'device_version': '12.11'}), '1211')
        self.assertEqual(lsusb.findVersion({'device_version': 'invalid'}), '0000')
        self.assertEqual(lsusb.findVersion({}), '0000')

    def test_findString(self) -> None:
        item = {
            '_items': [{'manufacturer': 'Nested Corp'}],
            'bus_power_allocated': '500 mA',
            'location_id': '0x00121000',
            'manufacturer': '  Apple Inc.  ',
        }
        self.assertEqual(lsusb.findString(item, 'location', exclude = 'alloc'), '0x00121000')
        self.assertEqual(lsusb.findString(item, 'manufacturer'), 'Apple Inc.')
        self.assertEqual(lsusb.findString(item, 'missing'), '')

    def test_findLocation(self) -> None:
        self.assertEqual(lsusb.findLocation({'location_id': '1183744'}), '0x00121000')
        self.assertEqual(lsusb.findLocation({'location_id': '0x00220000'}), '0x00220000')
        self.assertEqual(lsusb.findLocation({}), '')

    def test_speedRank(self) -> None:
        self.assertEqual(lsusb.speedRank({'device_speed': '10 Gb/s'}), 10_000_000)
        self.assertEqual(lsusb.speedRank({'device_speed': '5 Gb/s'}), 5_000_000)
        self.assertEqual(lsusb.speedRank({'device_speed': '480 Mb/s'}), 480_000)
        self.assertEqual(lsusb.speedRank({'device_speed': '12 Mb/s'}), 12_000)
        self.assertEqual(lsusb.speedRank({'device_speed': '1.5 Mb/s'}), 1_500)
        self.assertEqual(lsusb.speedRank({'device_speed': '500 Kb/s'}), 500)
        self.assertEqual(lsusb.speedRank({'device_speed': 'super_speed_plus'}), 10_000_000)
        self.assertEqual(lsusb.speedRank({'device_speed': 'super_speed'}), 5_000_000)
        self.assertEqual(lsusb.speedRank({'device_speed': 'high_speed'}), 480_000)
        self.assertEqual(lsusb.speedRank({'device_speed': 'full_speed'}), 12_000)
        self.assertEqual(lsusb.speedRank({'device_speed': 'low_speed'}), 1_500)
        self.assertEqual(lsusb.speedRank({'_name': 'USB 3.0 Hub'}), 5_000_000)
        self.assertEqual(lsusb.speedRank({'_name': 'USB 2.0 Hub'}), 480_000)
        self.assertEqual(lsusb.speedRank({}), 0)

    def test_getBusNumber(self) -> None:
        self.assertEqual(lsusb.getBusNumber({'location_id': '0x00000000'}), 0)
        self.assertEqual(lsusb.getBusNumber({'location_id': '0x02100000'}), 2)
        self.assertEqual(lsusb.getBusNumber({'location_id': str(1 << 24)}), 1)
        self.assertEqual(lsusb.getBusNumber({}), -1)


class TestWalkAndMain(TestCase):
    def test_walk_sorting_formatting_and_warnings(self) -> None:
        tier6_hub = {
            '_name': 'Tier 6 Hub',
            'vendor_id': '0x9999',
            'product_id': '0x0006',
            'device_speed': '480 Mb/s',
            'serial_num': 'not provided',
        }

        tier5_hub = {
            '_name': 'Generic Hub',
            'vendor_id': '0x9999',
            'product_id': '0x0005',
            'device_speed': '480 Mb/s',
            '_items': [tier6_hub],
        }

        tier4_hub = {
            '_name': 'Generic Hub',
            'vendor_id': '0x9999',
            'product_id': '0x0005',
            'device_speed': '480 Mb/s',
            '_items': [tier5_hub],
        }

        tier3_hub = {
            '_name': 'Outer Hub',
            'vendor_id': '0x9999',
            'product_id': '0x0003',
            'device_speed': '480 Mb/s',
            '_items': [tier4_hub],
        }

        slow_device = {
            '_name': 'Logitech Unifying Receiver',
            'vendor_id': '0x046d',
            'product_id': '0xc52b',
            'device_version': '12.11',
            'device_speed': '12 Mb/s',
            'serial_num': 'ABC12345',
            'driver': 'IOUSBHostHIDDevice',
        }

        fast_hub = {
            '_name': 'Root Hub',
            'vendor_id': '0x9999',
            'product_id': '0x0002',
            'device_speed': '480 Mb/s',
            '_items': [tier3_hub],
        }

        with mockUsbDb(), patch('sys.stdout', new_callable = StringIO) as fake_out:
            lsusb.walk([slow_device, fast_hub])

        lines = [stripAnsi(line) for line in fake_out.getvalue().splitlines() if line.strip()]
        self.assertTrue(lines[0].startswith('├── 🔀 Root Hub 480 Mb/s'))
        self.assertTrue(lines[-1].startswith('└── ⌨️  Logitech Unifying Receiver 12 Mb/s'))
        self.assertIn('046d:c52b:1211:ABC12345 | IOUSBHostHIDDevice', lines[-1])
        self.assertFalse(any('not provided' in line for line in lines))
        self.assertTrue(any('└── 🔀 * 480 Mb/s' in line for line in lines))
        self.assertTrue(any('🛑 Tier 6 Hub' in line for line in lines))

    def test_hub_under_display_icon_and_bold_styling(self) -> None:
        child_hub = {
            '_name': 'Apple Cinema Display 20" USB 2.0 Hub',
            'vendor_id': '0x05ac',
            'product_id': '0x9130',
            'device_speed': '480 Mb/s',
        }

        parent_display = {
            '_name': 'Apple Cinema Display 20"',
            'vendor_id': '0x05ac',
            'product_id': '0x9130',
            'device_speed': '480 Mb/s',
            '_items': (child_hub,),
        }

        billboard = {
            '_name': 'WAVLINK Billboard USB-C Controller',
            'vendor_id': '0x1d5c',
            'product_id': '0x7102',
            'device_speed': '12 Mb/s',
        }

        with mockUsbDb(), patch('sys.stdout', new_callable = StringIO) as fake_out:
            lsusb.walk([parent_display, billboard])

        raw_lines = [line for line in fake_out.getvalue().splitlines() if line.strip()]
        self.assertIn(f'{lsusb.BOLD}Apple Cinema Display 20" 1680x1050 USB 2.0 Hub{lsusb.RESET}', raw_lines[0])
        self.assertIn('└── 🔀 ', stripAnsi(raw_lines[1]))
        self.assertNotIn(f'{lsusb.BOLD}{lsusb.RESET}', raw_lines[1])
        self.assertNotIn(f'{lsusb.BOLD}WAVLINK Billboard', raw_lines[2])

    def test_main_sorts_buses_and_handles_missing_ids(self) -> None:
        payload = {
            'SPUSBHostDataType': [
                {
                    '_name': 'USB 3.1 Bus',
                    'location_id': '0x02000000',
                    'driver': 'AppleT6000USBXHCI',
                },
                {
                    '_name': 'USB 3.1 Bus',
                    'location_id': '0x00000000',
                    'driver': 'AppleT6000USBXHCI',
                    '_items': [{'_name': 'Mystery Virtual Device'}],
                },
            ],
        }

        with (
            mockUsbDb(),
            patch.object(lsusb, 'check_output', return_value = jsonDumps(payload).encode('utf-8')),
            patch('sys.stdout', new_callable = StringIO) as fake_out,
        ):
            lsusb.main()

        lines = [stripAnsi(line) for line in fake_out.getvalue().splitlines() if line.strip()]
        self.assertEqual(lines[0], '🔌 USB 3.1 Bus 0 | AppleT6000USBXHCI')
        self.assertEqual(lines[1], '└── 🔹 Mystery Virtual Device | Unknown Vendor | 0000:0000:0000')
        self.assertEqual(lines[2], '🔌 USB 3.1 Bus 2 | AppleT6000USBXHCI')

    def test_alternative_macos_key_names_and_non_mapping_buses(self) -> None:
        payload = {
            'SPUSBHostDataType': [
                'unexpected-string-entry',
                None,
                {
                    '_name': 'USB 3.1 Bus',
                    'location_id': '0x00000000',
                    '_items': [
                        {
                            '_name': 'Legacy Key Format Device',
                            'USB Vendor ID': '0x046d',
                            'USB Product ID': '0xc52b',
                            'Device Version': '0x1211',
                            'USB Serial Number': 'SN999',
                            'USB Speed': '12 Mb/s',
                        },
                    ],
                },
            ],
        }

        with (
            mockUsbDb(),
            patch.object(lsusb, 'check_output', return_value = jsonDumps(payload).encode('utf-8')),
            patch('sys.stdout', new_callable = StringIO) as fake_out,
        ):
            lsusb.main()

        plain = stripAnsi(fake_out.getvalue())
        self.assertIn('Logitech Unifying Receiver 12 Mb/s | Logitech, Inc. | 046d:c52b:1211:SN999', plain)

    def test_main_error_exits(self) -> None:
        error_cases: Iterable[Mapping[str, Any]] = (
            {'return_value': b'{"SPUSBHostDataType": []}'},
            {'return_value': b'not-valid-json'},
            {'side_effect': SubprocessError('failed')},
        )

        for kwargs in error_cases:
            with (
                self.subTest(kwargs = kwargs),
                patch.object(lsusb, 'check_output', **kwargs),
                patch('sys.stdout', new_callable = StringIO),
                self.assertRaises(SystemExit) as ctx,
            ):
                lsusb.main()
            self.assertEqual(ctx.exception.code, 1)

if __name__ == '__main__':
    unittestMain(verbosity = 2)
