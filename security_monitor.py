"""
Wolfex Assistant - Security Monitoring
Relays REAL security info from tools already on your Windows PC (Defender, ARP table).
Does NOT scan, probe, or attack anything - only reads status that's already there,
about your own machine and your own local network.
"""

import subprocess


def get_defender_status() -> str:
    """
    Asks Windows Defender directly for its current status via PowerShell.
    """
    try:
        result = subprocess.run(
            ["powershell", "-Command",
             "Get-MpComputerStatus | Select-Object AntivirusEnabled, "
             "RealTimeProtectionEnabled, AntivirusSignatureLastUpdated | Format-List"],
            capture_output=True, text=True, timeout=15
        )
        output = result.stdout.strip()
        if not output:
            return "I couldn't read Defender's status - it might be managed by a different antivirus."

        av_on = "True" in output.split("AntivirusEnabled")[1].split("\n")[0] if "AntivirusEnabled" in output else None
        rt_on = "True" in output.split("RealTimeProtectionEnabled")[1].split("\n")[0] if "RealTimeProtectionEnabled" in output else None

        status_bits = []
        if av_on is True:
            status_bits.append("antivirus is on")
        elif av_on is False:
            status_bits.append("antivirus is OFF")
        if rt_on is True:
            status_bits.append("real-time protection is active")
        elif rt_on is False:
            status_bits.append("real-time protection is OFF")

        if status_bits:
            return "Security check: " + ", ".join(status_bits) + "."
        return "Security check ran, but I couldn't parse the details clearly."

    except Exception as e:
        return f"I couldn't check your security status: {e}"


def get_recent_threats() -> str:
    """
    Asks Windows Defender for any recently detected threats.
    """
    try:
        result = subprocess.run(
            ["powershell", "-Command",
             "Get-MpThreatDetection | Select-Object -First 5 ThreatName, InitialDetectionTime | Format-List"],
            capture_output=True, text=True, timeout=15
        )
        output = result.stdout.strip()
        if not output:
            return "No recent threats found - you're clear."
        return "Recent detections found:\n" + output

    except Exception as e:
        return f"I couldn't check for recent threats: {e}"


def list_connected_devices() -> str:
    """
    Lists devices currently visible on your local network, using Windows' own ARP table
    (the same info your router's admin page would show) - reads only, doesn't scan/probe.
    """
    try:
        result = subprocess.run(["arp", "-a"], capture_output=True, text=True, timeout=10)
        lines = [l.strip() for l in result.stdout.splitlines() if l.strip()]

        device_lines = [l for l in lines if l[0].isdigit()]
        count = len(device_lines)

        if count == 0:
            return "I couldn't find any devices on the network right now."

        return (f"I can see {count} device entries on your local network right now. "
                f"For exact names, check your router's admin page or the Fing app - "
                f"this list only shows IP and hardware addresses, not device names.")

    except Exception as e:
        return f"I couldn't check connected devices: {e}"
