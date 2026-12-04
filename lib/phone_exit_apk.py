"""UI driver for the pinned phone-exit demo; never contacts a router."""
import re
import subprocess
import time
import xml.etree.ElementTree as ET

PACKAGE = "org.fips.android.phoneexitdemo"
ACTIVITY = f"{PACKAGE}/org.fips.android.MainActivity"
SHA256 = "61b4ea3a0097ac2d740d99f8b451b829e2aa6815d3f3a06c262088f50ddd7aa0"
# Public test identity only; no private key or network connection is needed.
BUYER = "npub1eexz95vhtaldxp6yjjx58adnulwns6hr6n97qcjalk5kn06n9p3q4tk9ln"


class PhoneExitUI:
    def __init__(self, device, directory):
        self.device = device
        self.directory = directory
        directory.mkdir(parents=True, exist_ok=True)

    def command(self, *args, timeout=30, check=True):
        result = subprocess.run(self.device._base + list(args), capture_output=True,
                                text=True, timeout=timeout)
        if check:
            assert result.returncode == 0, f"ADB {args}: {result.stdout} {result.stderr}"
        return result

    def nodes(self):
        raw = self.device.ui_xml()
        assert "<hierarchy" in raw, f"UI dump unavailable (not a product pass): {raw}"
        return ET.fromstring(raw[raw.index("<?xml"):])

    def evidence(self, label):
        root = self.nodes()
        ET.ElementTree(root).write(self.directory / f"{label}.xml", encoding="unicode")
        assert self.device.screenshot(str(self.directory / f"{label}.png")), "Screenshot failed"
        return root

    def find(self, rid, scrolls=0):
        for attempt in range(scrolls + 1):
            root = self.nodes()
            for node in root.iter("node"):
                if node.get("resource-id") == f"{PACKAGE}:id/{rid}":
                    # Avoid elements obscured by the bottom navigation bar.
                    bounds = list(map(int, re.findall(r"\d+", node.get("bounds", ""))))
                    nav = root.find(f".//node[@resource-id='{PACKAGE}:id/bottom_nav']")
                    bottom = int(re.findall(r"\d+", nav.get("bounds"))[1]) if nav is not None else 10000
                    if len(bounds) == 4 and (rid.startswith("nav_") or bounds[3] <= bottom) and bounds[3] - bounds[1] >= 20:
                        print(f"PHONE_EXIT_UI rid={rid} scrolls={attempt} attrs={node.attrib}")
                        return node
            if attempt < scrolls:
                self.device.swipe(160, 480, 160, 210, 500)
        self.evidence(f"missing-{rid}")
        raise AssertionError(f"Visible {rid} not found after {scrolls} bounded scrolls")

    def tap(self, rid):
        self.device.tap_bounds(self.find(rid).get("bounds"))

    def launch(self):
        self.command("shell", "am", "force-stop", PACKAGE)
        out = self.command("shell", "am", "start", "-W", "-n", ACTIVITY).stdout
        assert "Status: ok" in out, f"Launch failed: {out}"
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            focus = self.device.shell("dumpsys window displays")
            if any(PACKAGE in line and "mCurrentFocus=" in line for line in focus.splitlines()):
                return
            time.sleep(.25)
        raise AssertionError("Demo activity did not gain focus within 15 seconds")

    def settings(self):
        for _ in range(8):
            root = self.nodes()
            if root.find(f".//node[@resource-id='{PACKAGE}:id/phone_exit_enabled']") is not None:
                return
            if root.find(".//node[@text='Find nearby FIPS hotspots?']") is not None:
                button = root.find(".//node[@text='Not now']")
                assert button is not None, "Missing Not now button"
                self.device.tap_bounds(button.get("bounds"))
            else:
                self.tap("nav_settings")
            time.sleep(1)
        self.evidence("settings-navigation-blocked")
        raise AssertionError("Settings unreachable after bounded dialog/navigation handling")

    def enter(self, value):
        self.tap("phone_exit_peer")
        self.command("shell", "input", "text", value)
        self.device.press_key("KEYCODE_BACK")
        assert self.find("phone_exit_peer").get("text") == value, "Buyer input injection did not match requested text"

    def state(self, label, expected, persisted=False):
        root = self.evidence(label)
        switch = root.find(f".//node[@resource-id='{PACKAGE}:id/phone_exit_enabled']")
        assert switch is not None, f"{label}: phone-exit switch absent"
        assert switch.get("checked") == str(expected).lower(), f"{label}: unexpected switch state {switch.attrib}"
        result = self.command("shell", "run-as", PACKAGE, "cat",
                              f"/data/data/{PACKAGE}/shared_prefs/fips.xml", check=False)
        if result.returncode:
            print(f"PHONE_EXIT_PREF {label} evidence=UI_ONLY run-as unavailable: {result.stderr.strip()}")
            return
        prefs = ET.fromstring(result.stdout)
        safe = {n.get('name'): n.get('value', n.text) for n in prefs
                if n.get('name', '').startswith('phone_exit') or n.get('name') == 'auto_update_check'}
        print(f"PHONE_EXIT_PREF {label} evidence=UI_AND_RUN_AS values={safe}")
        (self.directory / f"{label}-prefs.txt").write_text(repr(safe) + "\n")
        value = safe.get("phone_exit_enabled")
        assert value == str(expected).lower() or (not persisted and not expected and value is None), f"{label}: persisted phone_exit_enabled={value!r}"
