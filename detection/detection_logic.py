
def detect_potential_crash(acceleration, rotation, speed_change):
    if acceleration < 0 or rotation < 0 or speed_change < 0:
        return {
            "alert": False,
            "reason": "Invalid sensor input (values cannot be negative)"
        }

    unusual_motion = (
        acceleration >= 15 and
        rotation >= 100 and
        speed_change >= 20
    )

    if unusual_motion:
        return {
            "alert": True,
            "reason": f"High impact detected! (Accel: {acceleration}, Rot: {rotation}, Speed Drop: {speed_change})"
        }

    return {
        "alert": False,
        "reason": "Normal driving conditions. No crash detected."
    }
