"""Which camera, which microphone and which picture size. SPDX-License-Identifier: GPL-3.0-or-later

The person's choice is kept. A device that is not there now is still shown, and never swapped for another one.
"""
SIZES = ((720, "720p, smaller files"), (1080, "Up to 1080p"), (4320, "The camera's largest"))
SMOOTH = 23.9           # pictures a second. Some cameras offer their largest size only at 5


def _rate(fmt):
    """How near a format comes to 30 pictures a second, and how many it then gives."""
    top = fmt.maxFrameRate()
    return min(30.0, top) if fmt.minFrameRate() <= 30.5 else top


def best_format(formats, most=1080):
    """The largest smooth picture that is no higher than `most`. None: the camera names no format, and Qt decides."""
    formats = [f for f in formats if f.resolution().height() > 0]
    if not formats:
        return None

    def worth(f):
        size, rate = f.resolution(), _rate(f)
        fits = size.height() <= most
        # Too high a picture is taken only when there is no other, and then the lowest one.
        return (fits, rate >= SMOOTH, size.width() * size.height() * (1 if fits else -1), -abs(rate - 30), -f.maxFrameRate())

    return max(formats, key=worth)


def describe(fmt):
    if fmt is None:
        return ""
    size = fmt.resolution()
    return "%d × %d, %g pictures a second" % (size.width(), size.height(), round(_rate(fmt), 1))


def name_of(device):
    """{id, name}: what is kept of a chosen device."""
    raw = device.id()
    try:
        key = bytes(raw).hex()
    except (TypeError, ValueError):
        key = str(raw)
    return {"id": key, "name": device.description()}


def find(devices, kept, twins=()):
    """The place of the kept device. Another USB socket gives it another id, so one device with the same name counts too,
    but none of `twins`: the ids of those that were connected beside it."""
    if not kept:
        return None
    known = [name_of(d) for d in devices]
    same = [i for i, d in enumerate(known) if d["id"] == kept.get("id")] or [
        i for i, d in enumerate(known) if d["name"] == kept.get("name")]
    return same[0] if len(same) == 1 and (known[same[0]]["id"] == kept.get("id") or known[same[0]]["id"] not in twins) else None


def fill(box, devices, kept, default=None, twins=()):
    """Show the devices in a list box, the kept one chosen. Returns the name of a kept device that is missing, or ""."""
    box.blockSignals(True)
    try:
        box.clear()
        for device in devices:
            box.addItem(device.description(), device)
        place, missing = find(devices, kept, twins), ""
        if place is None and kept:
            missing = kept.get("name") or "The chosen device"
            box.insertItem(0, missing + " (not connected)", None)
            place = 0
        elif place is None:
            place = next((i for i, d in enumerate(devices) if default is not None and d.id() == default.id()), 0)
        box.setCurrentIndex(place if box.count() else -1)
        return missing
    finally:
        box.blockSignals(False)
