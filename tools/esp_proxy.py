"""Use an ESPHome Bluetooth proxy (ESP32) as the BLE adapter for the tools in this folder.

With --proxy, the PC talks to the ESP32 over Wi-Fi and the ESP32 talks to the mower over BLE,
so the laptop can stay indoors. Uses bleak-esphome + habluetooth, which replace bleak.BleakScanner
and bleak.BleakClient once set up; tools must therefore call bleak.BleakScanner / bleak.BleakClient
at call time rather than importing the classes directly.

The proxy needs `bluetooth_proxy: active: true` in its ESPHome config (see esphome/).
"""

from __future__ import annotations

import argparse
import asyncio
import os
from collections.abc import Awaitable, Callable

import habluetooth
from bleak_esphome import APIConnectionManager, ESPHomeDeviceConfig

KEY_ENV = "CLOUDHAWK_PROXY_KEY"


class _Manager(habluetooth.BluetoothManager):
    """The base class logs an error for every advertisement unless this is implemented."""

    def _discover_service_info(self, service_info) -> None:  # noqa: D401 - no-op hook
        pass


def add_proxy_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--proxy",
        action="append",
        metavar="HOST",
        help="ESPHome Bluetooth proxy to use instead of the PC's Bluetooth (IP or name.local); repeatable",
    )
    parser.add_argument(
        "--proxy-key",
        default=os.environ.get(KEY_ENV),
        help=f"the proxy's API encryption key (default: ${KEY_ENV})",
    )
    parser.add_argument(
        "--proxy-warmup",
        type=float,
        default=5.0,
        help="seconds to collect advertisements from the proxy before starting",
    )


async def run_with_proxy(args: argparse.Namespace, main: Callable[[], Awaitable[int]]) -> int:
    """Run `main()` with the proxies from args (or with the local adapter if none were given)."""
    if not args.proxy:
        return await main()

    await _Manager().async_setup()
    managers = [
        APIConnectionManager(ESPHomeDeviceConfig(address=host, noise_psk=args.proxy_key))
        for host in args.proxy
    ]
    try:
        tasks = [asyncio.create_task(m.start()) for m in managers]
        done, pending = await asyncio.wait(tasks, timeout=15)
        for task in pending:
            task.cancel()
        errors = [repr(t.exception()) for t in done if t.exception()]
        if pending or errors:
            print(f"Could not connect to proxy {', '.join(args.proxy)}: {'; '.join(errors) or 'timed out after 15 s'}")
            print("Check the address, that the ESP32 is online, and --proxy-key if the API is encrypted.")
            return 1
        print(f"Using Bluetooth proxy {', '.join(args.proxy)}; listening {args.proxy_warmup:.0f} s for advertisements ...")
        await asyncio.sleep(args.proxy_warmup)
        return await main()
    finally:
        await asyncio.gather(*(m.stop() for m in managers), return_exceptions=True)
