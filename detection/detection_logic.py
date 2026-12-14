def detect_potential_crash(acceleration,rotation,speed_change):
    if min(acceleration,rotation,speed_change)<0:return {"alert":False,"reason":"Invalid sensor input: values cannot be negative"}
    alert=acceleration>=15 and rotation>=100 and speed_change>=20
    return {"alert":alert,"reason":f"High impact detected (Accel: {acceleration}, Rot: {rotation}, Speed Drop: {speed_change})" if alert else "Normal driving conditions. No crash detected.","confidence":"illustrative","illustrative":True}
