#!/usr/bin/env python3
#
# Prints a nice list of USB devices on a macOS system
#
from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from enum import auto, IntEnum
from functools import total_ordering
from json import loads as jsonLoads, JSONDecodeError
from pathlib import Path
from re import escape, search
from subprocess import check_output, SubprocessError
from sys import exit as sysExit
from types import MappingProxyType
from typing import ClassVar, Final, Self

type Item = Mapping[str, object]

USB_BUS_TYPE: Final[str] = 'SPUSBHostDataType'  # Valid request for USB devices on macOS 27 Golden Gate

ZEROES: Final[str] = '0000'

# ANSI codes to beautify output
BOLD: Final[str] = '\033[1m'
DIM: Final[str] = '\033[2m'
RESET: Final[str] = '\033[0m'

APPLE_VENDOR_ID = '05ac'

VENDOR_ALIASES: Final[Mapping[str, str]] = MappingProxyType({
    'apple_vendor_id': APPLE_VENDOR_ID,
})

SPEED_SYMBOLS: Final[Mapping[str, int]] = MappingProxyType({
    'super_speed_plus': 10_000_000,  # 10 Gb/s (USB 3.1 Gen 2 / USB 3.2 Gen 2x1)
    'super_speed': 5_000_000,  # 5 Gb/s  (USB 3.0 / USB 3.1 Gen 1)
    'high_speed': 480_000,  # 480 Mb/s (USB 2.0)
    'full_speed': 12_000,  # 12 Mb/s  (USB 1.1)
    'low_speed': 1_500,  # 1.5 Mb/s (USB 1.0)
})

SPEED_UNITS: Final[Mapping[str, int]] = MappingProxyType({
    'gb/s': 1_000_000,
    'mb/s': 1_000,
    'kb/s': 1,
})

BUS_DRIVER_NAMES: Final[Mapping[str, str]] = MappingProxyType({
    'AppleT6000USBXHCI': "Thunderbolt 4 USB 3.2 Bus",
})

def commonPrefixLength(*strings: str) -> int:
    if not strings:
        return 0
    mins = min(strings)
    for (index, (c1, c2)) in enumerate(zip(min(strings), max(strings), strict = False)):
        if c1 != c2:
            return index
    return len(mins)

def anyWordIn(line: str, *words: str) -> bool:
    line = line.lower()
    return any(search(rf'\b{escape(word)}\b', line) for word in words)


class DeviceKind(IntEnum):
    CAMERA = (auto(), '📹', ('brio', 'camera', 'capture', 'video', 'webcam',))
    HID = (auto(), '⌨️', ('hid', 'keyboard', 'mouse', 'receiver', 'unifying',))
    DISK = (auto(), '💽', ('disk', 'drive', 'flash', 'hdd', 'sata', 'ssd', 'storage',))
    CONTROLLER = (auto(), '⚙️', ('billboard', 'bridge', 'controller',))
    DISPLAY = (auto(), '🖥️', ('cinema', 'display', 'displaylink', 'monitor',))
    CARD = (auto(), '🔐', ('card', 'ccid', 'fido', 'jacarta', 'key', 'piv', 'rutoken', 'smart card', 'token', 'yubikey', 'wwpass',))
    AUDIO = (auto(), '🎧', ('audio', 'dac', 'headphone', 'headset', 'mic', 'microphone', 'sound', 'speaker',))
    JOYSTICK = (auto(), '🕹️', ('3dconnexion', 'gamepad', 'joystick', 'spacenavigator',))
    PHONE = (auto(), '📱', ('android', 'iphone', 'mi', 'mobile', 'mtp', 'phone', 'pixel', 'ptp', 'redmi', 'smartphone',))
    HUB = (auto(), '🔀', ('hub',))
    BUS = (auto(), '🔌', ('bus',))
    EMPTY = (auto(), '○', ('empty',))
    OTHER = (auto(), '🔹', None)

    icon: str
    keywords: Sequence[str] | None

    def __new__(cls, value: int, icon: str, keywords: Sequence[str] | None) -> Self:
        obj = int.__new__(cls, value)
        obj._value_ = value
        assert 1 <= len(icon) <= 2, (repr(icon), len(icon))
        obj.icon = icon + ('  ' if '\ufe0f' in icon else ' ')
        obj.keywords = keywords
        return obj

    @classmethod
    def getByLabel(cls, label: str) -> Self:
        for kind in cls:
            if kind.keywords is None or anyWordIn(label, *kind.keywords):
                return kind
        raise AssertionError("This should have never happened")


@dataclass(frozen = True)
class USBClass:
    DEVICE_CLASSES: ClassVar[Mapping[int, USBClass]]

    name: str
    description: str
    subclasses: Mapping[int, str] = MappingProxyType({})

    @classmethod
    def describe(cls, classCode: int, subclassCode: int | None = None) -> str:
        if (deviceClass := cls.DEVICE_CLASSES.get(classCode)) is None:
            return f"Unknown Class (0x{classCode:02X})"
        if subclassCode is not None and subclassCode in deviceClass.subclasses:
            return f"{deviceClass.name} -> {deviceClass.subclasses[subclassCode]}"
        return deviceClass.name

USBClass.DEVICE_CLASSES = MappingProxyType({
    0x00: USBClass("Device", "Use class information in the Interface Descriptors"),
    0x01: USBClass("Audio", "Audio devices (speakers, microphones, sound cards)", MappingProxyType({
        0x01: "Audio Control",
        0x02: "Audio Streaming",
        0x03: "MIDI Streaming",
    })),
    0x02: USBClass("Communications and CDC Control", "Modems, network adapters, and serial ports", MappingProxyType({
        0x02: "Abstract Control Model (ACM / Serial)",
        0x06: "Ethernet Networking Control Model (ECM)",
        0x0D: "Network Control Model (NCM)",
    })),
    0x03: USBClass("HID (Human Interface Device)", "Keyboards, mice, joysticks, and 3D controllers"),
    0x05: USBClass("Physical", "Force feedback and physical interface devices"),
    0x06: USBClass("Image", "Still imaging devices, scanners, and cameras (PTP/MTP)"),
    0x07: USBClass("Printer", "Printers and plotters"),
    0x08: USBClass("Mass Storage", "USB flash drives, external hard drives, and card readers"),
    0x09: USBClass("Hub", "USB hubs"),
    0x0A: USBClass("CDC-Data", "Data plane interface paired with a CDC Control (0x02) interface"),
    0x0B: USBClass("Smart Card", "Smart card readers and security keys (CCID)"),
    0x0D: USBClass("Content Security", "Fingerprint readers and DRM security devices"),
    0x0E: USBClass("Video", "Webcams and video capture devices (UVC)"),
    0x0F: USBClass("Personal Healthcare", "Medical and health monitoring devices (PHDC)"),
    0x10: USBClass("Audio/Video Devices", "AVControl and streaming endpoints"),
    0x11: USBClass("Billboard Device Class", "USB Type-C Billboard device reporting Alternate Mode status"),
    0x12: USBClass("USB Type-C Bridge Class", "USB Type-C bridge controller"),
    0x13: USBClass("USB Bulk Display Protocol", "Display protocol over USB bulk endpoints"),
    0x14: USBClass("MCTP over USB Protocol", "Management Component Transport Protocol endpoint"),
    0x3C: USBClass("I3C Device Class", "MIPI I3C over USB interface"),
    0xDC: USBClass("Diagnostic Device", "USB compliance and diagnostic testing devices"),
    0xE0: USBClass("Wireless Controller", "Bluetooth adapters, Wi-Fi dongles, and RNDIS"),
    0xEF: USBClass("Miscellaneous", "Composite devices using Interface Association Descriptors (IAD)"),
    0xFE: USBClass("Application Specific", "Device Firmware Upgrade (DFU), IrDA, and Test/Measurement", MappingProxyType({
        0x01: "Device Firmware Upgrade (DFU)",
        0x02: "IRDA Bridge Device",
        0x03: "USB Test and Measurement Device (USBTMC)",
    })),
    0xFF: USBClass("Vendor Specific", "Proprietary device or interface protocol defined by the manufacturer"),
})


class USBDb:
    DB_PATH: Final[str] = '/opt/homebrew/share/misc/usb.ids'

    _NAME: Final[str] = '__name'

    CUSTOM_VENDORS: Final[Mapping[str, str]] = MappingProxyType({
        # `usb.ids` seems enough for now
    })

    APPLE20: Final[str] = 'Apple Cinema Display 20" 1680x1050 '
    APPLE23: Final[str] = 'Apple Cinema HD Display 23" 1920x1200 '
    U32D970Q: Final[str] = 'Samsung U32D970Q Display 32" 4K '
    WAVLINK: Final[str] = 'WAVLINK WL-UG69PD25 Pro '

    CUSTOM_NAMES: Final[Mapping[str, str]] = MappingProxyType({
        '0424:2021': U32D970Q + 'Brightness Controller I2C Bridge',
        '0424:2640': U32D970Q + 'internal USB 2.0 Hub',
        '0451:8140': U32D970Q + 'TUSB8041 USB 3.0 Hub',
        '0451:8142': U32D970Q + 'TUSB8041 USB 2.0 Hub',
        '046d:094a': 'Logitech BRIO 95 Video Camera',
        '046d:c626': '3Dconnexion SpaceNavigator 3D Mouse',
        '046d:c52b': 'Logitech Unifying Receiver',
        '05ac:9130': APPLE20 + 'USB 2.0 Hub',
        '05ac:9131': APPLE23 + 'USB 2.0 Hub',
        '05ac:9222': APPLE20 + 'HID/Brightness Controller',
        '05ac:9223': APPLE23 + 'HID/Brightness Controller',
        '0bc2:aa15': 'Seagate Basic 1TB STJL1000400 2.5" HDD',
        '0bda:9220': 'Samsung 970 EVO 500GB M.2 SSD :: UGREEN CM559 (90408) USB 3.2x2 20 Gb/s',
        '1a40:0101': 'Novolink USB 2.0 Hub',
        '1058:260f': 'WD My Passport 4TB 260F 2.5" HDD',
        '17e9:6000': WAVLINK + 'DisplayLink DL-6950 [5K/2x4K Graphics, 1 Gb Ethernet, Audio] USB 3.0',
        '1d5c:5500': WAVLINK + 'USB 3.0 Hub',
        '1d5c:5510': WAVLINK + 'USB 2.0 Hub',
        '1d5c:7102': WAVLINK + 'Billboard USB-C Controller',
        '21bb:0002': 'WWPass Key',
        '2537:1066': 'Norelsys NS1066 SATA-to-USB 3.0 Bridge Controller',
        '2717:ff10': 'Xiaomi 13 (PTP)',
        '2717:ff40': 'Xiaomi 13 (MTP)',
        '3302:332d': 'NICEHCK NK1 Ultra Upgraded USB-C to 3.5mm DAC',
    })

    db: Final[dict[str, dict[str, str]]] = {}

    def __init__(self) -> None:
        currentVendor: str | None = None

        try:
            f = Path(self.DB_PATH).open()  # noqa: SIM115
        except OSError as e:
            print(f"\nWARNING! USB ID database file not found: {e}\n")
            return

        with f:
            for line in f:
                if line.startswith("#") or not line.strip():  # Skip comments and empty lines
                    continue
                if line.startswith("C "):  # Stop when reaching the USB device classes section at the bottom
                    break
                if len(parts := line.strip().split('  ', 1)) == 2:
                    (uid, name) = parts
                    if not line.startswith("\t"):  # Vendor line (no leading whitespace, 4-char hex ID)
                        currentVendor = uid.lower()
                        self.db[currentVendor] = {self._NAME: name}
                    elif line.startswith('\t') and not line.startswith('\t\t'):  # Product line (starts with a single tab)
                        if currentVendor:
                            self.db[currentVendor][uid.lower()] = name

    def getVendorName(self, vendorID: str | None, vendorName: str | None = None) -> str:
        if vendorID is None:
            return vendorName \
                or "Unknown Vendor"

        assert len(vendorID) == 4, (repr(vendorID), len(vendorID))

        return self.CUSTOM_VENDORS.get(vendorID) \
            or vendorName \
            or self.db.get(vendorID, {}).get(self._NAME) \
            or "Unnamed Vendor"

    def getProductName(self, vendorID: str | None, productID: str | None, deviceName: str | None = None, parentVendorID: str | None = None, parentProductID: str | None = None) -> str:
        if ret := self.CUSTOM_NAMES.get(f'{vendorID}:{productID}'):
            return ret

        if vendorID is None and productID is None and deviceName:
            return deviceName

        if vendorID is None or productID is None:
            assert vendorID or productID, (vendorID, productID)
            if ret := self.CUSTOM_NAMES.get(f'{vendorID or ZEROES}:{(parentProductID if vendorID == parentVendorID else None) or ZEROES}'):
                return ret

        return self.db.get(vendorID or ZEROES, {}).get(productID or ZEROES) \
            or deviceName \
            or "Unnamed Device"

@total_ordering
class Device:
    USB_DB: Final[USBDb] = USBDb()

    item: Item
    isBus: bool
    driver: str | None
    name: str | None
    hardwareType: str | None
    location: str | None
    level: int
    portNumber: int | None
    vendorID: str | None
    productID: str | None
    version: str | None
    serialNumber: str | None
    vendor: str | None
    label: str
    displayLabel: str
    mounts: str
    kind: DeviceKind
    prefix: str
    isHub: bool
    icon: str
    childrenItems: Sequence[Item] | None
    children: Sequence[Device] | None

    def __init__(self, item: Item, parent: Device | None = None, prefix: str = '', *, isBus: bool = False) -> None:
        parentLabel = parent.label if parent else ''
        parentVendorID = parent.vendorID if parent else None
        parentProductID = parent.productID if parent else None

        self.item = item
        self.isBus = isBus
        self.prefix = prefix

        self.driver = self.findString('driver')
        self.name = self.findString('_name')

        if self.isBus:
            assert not prefix, prefix
            if self.name in ('', 'USB Bus', 'USB 3.1 Bus'):  # pylint: disable=use-set-for-membership
                self.name = BUS_DRIVER_NAMES.get(self.driver or '') or self.name or "USB Bus"

        self.hardwareType = self.findString('hardware')

        if (location := self.findString('location', exclude = 'alloc')) \
                and location.isascii() and location.isdigit():
            self.location = f'0x{int(location):08x}'
        else:
            self.location = location

        self.level = 0  # Valid values are 1..7
        self.portNumber = None  # 0+ for buses, typically 1..4 for hubs

        if m := search(r'0x([0-9a-fA-F]+)', self.location or ''):
            value = int(m.group(1), 16)
            for self.level in range(7, 0, -1):
                if portNumber := value & 0xf:
                    self.portNumber = portNumber
                    break
                value >>= 4
            else:
                self.portNumber = 0
        assert self.level, self.level
        assert self.isBus ^ self.level != 1, (self.isBus, self.level)

        self.vendorID = self.findID('vendor')
        self.productID = self.findID('product')
        self.version = self.findID('version')

        self.serialNumber = self.findString('serial')
        if not self.serialNumber or self.serialNumber.lower() == 'not provided':
            self.serialNumber = None

        self.vendor = self.USB_DB.getVendorName(self.vendorID or parentVendorID, self.findString('vendorname'))
        self.label = self.USB_DB.getProductName(self.vendorID, self.productID, self.name, parentVendorID, parentProductID)
        self.mounts = f"[{', '.join(sorted(mounts))}]" if (mounts := self.getMountPoints()) else ''
        # classInfo = USBClasses.describe(USBClasses.DATA_CLASSES.get())

        self.kind = DeviceKind.getByLabel(self.label)
        self.isHub = anyWordIn(self.label, 'hub')

        self.childrenItems = items if isinstance(items := self.item.get('_items'), (list, tuple)) else None

        self.displayLabel = '*' if self.label == parentLabel else self.label  # Simplifies display of nested identical hubs
        if self.isHub \
                and (maxLen := max(len(self.label), len(parentLabel))) \
                and commonPrefixLength(self.label, parentLabel) / maxLen > 0.4:
            self.icon = DeviceKind.HUB.icon  # Make sure a hub inside a hub has a 'hub' icon even if parent has another icon, like 'display'
        else:
            self.icon = self.kind.icon

        self.isInfra = (self.isHub and anyWordIn(parentLabel, 'hub') and self.icon.startswith('🔀')) \
                    or (anyWordIn(self.label, 'billboard') and self.icon.startswith('⚙️'))

        self.speed = self.findString('speed')
        self.power = self.findString('power')

        self._rank: tuple[str | int | float | None, ...] = (self.portNumber,) if self.isBus else (
            hubRank := 0 if self.childrenItems is None else 2 if self.childrenItems else 1,
            -self._numericSpeed() if hubRank else 0,
            -commonPrefixLength((self.name or '').lower(), parentLabel or ''),
            self.portNumber,
        )

    def printLines(self, *, isLast: bool = False) -> None:
        prefix = f'{self.prefix}{'' if self.level <= 2 else '    ' if isLast else '│   '}'
        branch = '' if self.isBus else '└── ' if isLast else '├── '
        hardwareType = 'built-in ' if self.hardwareType == 'Built-in' and not self.isBus else ''
        portPrefixData = ' '.join(v for v in (f'{self.level}:{self.portNumber}', hardwareType) if v)
        portPrefix = f'{DIM}{portPrefixData}{RESET} ' if portPrefixData else ''

        warning = ('🛑 ' if self.level >= 6 else '\b\033[1;31m│\033[0m ') \
                    if self.isHub and self.level >= 5 else ''  # Warn about deeply nested hubs: their child devices would not be usable

        formattedName = self.displayLabel if self.isInfra else f'{BOLD}{self.displayLabel}{RESET}'  # Making infrastructure device names not bold

        metaData = [v for v in (self.speed, self.power) if v]
        if not metaData and self.isBus:
            metaData.append('10 Gb/s')
        meta = f' {' '.join(metaData)}' if metaData else ''
        vendor = '' if self.isBus else f' | {self.vendor}'

        idBlock = f' | {self.vendorID or ZEROES}:{self.productID or ZEROES}:{self.version}{f':{self.serialNumber}' if self.serialNumber else ''}' \
                     if self.vendorID or self.productID or self.version or self.serialNumber \
                     else ''

        tail = f' | {self.driver}' if self.driver else ''
        print(f"{RESET}{DIM}{prefix}{branch}{RESET}{portPrefix}{self.icon}{warning}{self.mounts or ''}{formattedName}{DIM}{meta}{vendor}{idBlock} @{self.location}{tail}{RESET}")

        if not self.childrenItems:
            return

        children = tuple(sorted(Device(childItem, self, prefix) for childItem in self.childrenItems))  # ToDo: Merge USB 3/2 hubs, add empty ports
        numChildren = len(children)
        for (n, child) in enumerate(children, 1):
            child.printLines(isLast = (n == numChildren))  # pylint: disable=superfluous-parens

        # ToDo: Merge USB 3/2 hubs

    # def __hash__(self) -> int:
    #     return hash(self.printLine)
    #
    # def __eq__(self, other: object) -> bool:
    #     if not isinstance(other, Device):
    #         return NotImplemented
    #     return self.location == other.location

    def __lt__(self, other: object) -> bool:
        if not isinstance(other, Device):
            return NotImplemented
        return self._rank < other._rank  # pylint: disable=protected-access

    @staticmethod
    def cleanHex(obj: object) -> str | None:
        if obj is None or isinstance(obj, bool):
            return None

        if isinstance(obj, int):
            return f'{obj & 0xffff:04x}' if obj >= 0 else None

        if not (parts := str(obj).strip().split()):
            return None

        part = parts[0].lower()
        if unaliased := VENDOR_ALIASES.get(part):
            return unaliased

        if part.startswith('0x'):
            try:
                return f'{int(part, 16) & 0xffff:04x}'
            except ValueError:
                return None

        if '.' in part and (digits := part.replace('.', '')).isascii() and digits.isdigit():
            return digits.zfill(4)[-4:]

        if part.isascii() and part.isdigit():
            return f'{int(part) & 0xffff:04x}'

        if len(part) <= 4 and all(c in '0123456789abcdef' for c in part):
            return part.zfill(4)

        return None

    def findID(self, substring: str) -> str | None:
        for (k, v) in self.item.items():
            if isinstance(v, (list, tuple, Mapping)):
                continue
            if substring in k.lower():
                return self.cleanHex(v) or None
        return None

    # def findVersion(self) -> str | None:
    #     for (k, v) in self.item.items():
    #         if isinstance(v, (list, tuple, Mapping)):
    #             continue
    #         if 'version' in k.lower():
    #             return self.cleanHex(v) or None
    #     return None

    def findString(self, substring: str, *, exclude: str = '', default: str | None = None) -> str | None:
        for (k, v) in self.item.items():
            if isinstance(v, (list, tuple, Mapping)):
                continue
            kl = k.lower()
            if substring in kl and (not exclude or exclude not in kl):
                return str(v).strip()
        return default

    def _numericSpeed(self) -> int | float:  # Returns speed in Kbit/s
        if not (speedStr := self.findString('speed')):
            return 0

        speedStr = speedStr.lower()

        if m := search(r'([\d.]+)\s*(gb/s|mb/s|kb/s)', speedStr):
            return float(m.group(1)) * SPEED_UNITS[m.group(2)]

        for (symbol, speed) in SPEED_SYMBOLS.items():
            if symbol in speedStr:
                return speed

        if self.name:
            if 'usb3' in self.name or 'usb 3' in self.name:
                return SPEED_UNITS['super_speed']
            if 'usb2' in self.name or 'usb 2' in self.name:
                return SPEED_UNITS['high_speed']

        return 0

    def getMountPoints(self) -> Sequence[str]:
        if not isinstance(medias := self.item.get("Media"), (list, tuple)) or not medias:
            return ()

        mounts: list[str] = []
        for media in medias:
            if not isinstance(media, Mapping) or not (volumes := media.get("volumes")):
                continue
            for volume in volumes:
                if not isinstance(volume, Mapping) or not (mount := volume.get("mount_point")):
                    continue
                mounts.append(str(mount))
        return tuple(mounts)


def main() -> None:
    try:
        jsonBytes: bytes = check_output(('/usr/sbin/system_profiler', USB_BUS_TYPE, '-json'), env = {'LC_ALL': 'en_US.UTF-8'})  # noqa: S603
        buses = jsonLoads(jsonBytes).get(USB_BUS_TYPE)

        if not isinstance(buses, (list, tuple)) or \
           not (buses := tuple(b for b in buses if isinstance(b, Mapping))):
            print("\nERROR: No USB buses found\n")
            sysExit(1)
    except (JSONDecodeError, OSError, SubprocessError) as e:
        print(f"\nERROR! Failed to load USB devices information: {e}\n")
        sysExit(1)

    assert all(isinstance(b, Mapping) for b in buses), buses

    print()
    for bus in sorted(Device(b, isBus = True) for b in buses):
        bus.printLines()
    print()

if __name__ == '__main__':
    main()
