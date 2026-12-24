addition_begin=time.clock_gettime_ns(time.CLOCK_BOOTTIME)
codes=[]
cards=[]
errors=[]
identity_ok=False
stage='pins'
def checked(name,*args):
    global stage
    stage=name
    rc=getattr(nv,name)(*args)
    codes.append([name,rc])
    if rc!=0:
        raise RuntimeError(name)
try:
    pins=__BOUND_UUIDS__
    assert len(pins)==len(set(pin.lower() for pin in pins))==4
    stage='library'
    import ctypes as C
    nv=C.CDLL('libnvidia-ml.so.1')
    checked('nvmlInit_v2')
    try:
        count=C.c_uint()
        checked('nvmlDeviceGetCount_v2',C.byref(count))
        stage='count'
        assert count.value==4
        handles=[]
        for i,pin in enumerate(pins):
            dev=C.c_void_p()
            checked('nvmlDeviceGetHandleByIndex_v2',i,C.byref(dev))
            stage='handle'
            assert dev.value and dev.value not in handles
            handles.append(dev.value)
            uuid=C.create_string_buffer(96)
            checked('nvmlDeviceGetUUID',dev,uuid,96)
            stage='uuid'
            assert uuid.value.decode('ascii')==pin
            temp=C.c_uint()
            flags=C.c_ulonglong()
            checked('nvmlDeviceGetTemperature',dev,0,C.byref(temp))
            checked('nvmlDeviceGetCurrentClocksThrottleReasons',dev,C.byref(flags))
            cards.append(dict(index=i,bound=True,celsius=temp.value,thermal=flags.value&96))
    except Exception:
        errors.append(stage)
    finally:
        checked('nvmlShutdown')
except Exception:
    errors.append(stage)
finally:
    try:
        identify()
        identity_ok=True
    except Exception:
        errors.append('identity')
addition_end=time.clock_gettime_ns(time.CLOCK_BOOTTIME)
complete=not errors and identity_ok and len(cards)==4 and len(codes)==19
stock_ok=complete and all(0<r['celsius']<=90 and r['thermal']==0 for r in cards)
thermal351=dict(begin=addition_begin,end=addition_end,codes=codes,cards=cards,errors=errors,identity_ok=identity_ok,complete=complete,stock_ok=stock_ok)
