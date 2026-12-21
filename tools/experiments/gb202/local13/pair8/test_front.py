"""Fictitious ss rows only. No sockets or subprocesses."""
from pathlib import Path
import runpy
import unittest

api = runpy.run_path(str(Path(__file__).with_name("front.py")))
front, retained = api["front"], api["retained"]
during = api["during"]
VIP, CLIENT = "192.0.2.1", "198.51.100.1"
OWNER = 'users:(("python3",pid=1234,fd=5))'
LISTEN = f"LISTEN 0 128 {VIP}:30000 0.0.0.0:* {OWNER} ino:31 sk:5b <-> cubic"
PEER = f"{VIP}:30000 {CLIENT}:44000"
OK = (f"ESTAB 0 0 {PEER} {OWNER.replace('fd=5','fd=6')} ino:32 sk:5c <->\t"
      "cubic bytes_sent:25 bytes_acked:25 bytes_received:283")
OTHER = OK.replace("44000","44001").replace("ino:32","ino:33").replace("sk:5c","sk:5d")
TAIL = f"TIME-WAIT 0 0 {PEER} timer:(timewait,10sec,0) ino:0 sk:5c"


def view(*rows):
    return front("\n".join(rows)+"\n",VIP,1234)


class FrontTest(unittest.TestCase):
    def rejects(self, *rows):
        with self.assertRaises(ValueError) as error:
            view(*rows)
        for ip in (VIP,CLIENT):
            self.assertNotIn(ip,str(error.exception))

    def test_idle(self):
        self.assertEqual(view(LISTEN, TAIL, OTHER.replace(VIP,"127.0.0.1")),{})

    def test_upload_and_delivery(self):
        stream = OTHER.replace("ESTAB 0 0","ESTAB 0 800").replace("sent:25","sent:825")
        self.assertEqual(view(OK,LISTEN,stream),
                         {(CLIENT,44000):(32,"5c"),(CLIENT,44001):(33,"5d")})

    def test_listener(self):
        self.rejects(OK)
        self.rejects(LISTEN,LISTEN.replace("31","41").replace("5b","6b"))
        for old,new in ((" 0 128"," 1 128"),("1234","1"),(VIP,"0.0.0.0"),(VIP,"[::]"),
                        ("ino:31",""),("sk:5b",""),("0.0.0.0:*","*")):
            self.rejects(LISTEN.replace(old,new))

    def test_unsettled(self):
        for state in ("SYN-RECV","CLOSE-WAIT","LAST-ACK","CLOSING","FIN-WAIT-1","FIN-WAIT-2"):
            self.rejects(LISTEN,OK.replace("ESTAB",state))
        self.rejects(LISTEN,TAIL.replace("0 0","0 2"))

    def test_ambiguous(self):
        for old,new in (("pid=1234","pid=12345"),("ino:32","ino:0"),("sk:5c","sk:0"),
                        ("sk:5c","sk:ffffffffffffffff"),("44000","65536"),(CLIENT,"bad"),
                        ("acked:25","acked:26"),("ESTAB 0","ESTAB -2")):
            self.rejects(LISTEN,OK.replace(old,new))
        for field in ("bytes_acked:25","bytes_sent:25","bytes_received:283",
                      "ino:32","sk:5c",OWNER.replace("fd=5","fd=6")):
            self.rejects(LISTEN,OK.replace(field,""))
            self.rejects(LISTEN,OK+" "+field)
            self.rejects(LISTEN,OK.replace(field,field.split(":")[0]+":0"))
        for old,new in (("44001","44000"),("33","32"),("5d","5c")):
            self.rejects(LISTEN,OK,OTHER.replace(old,new))

    def test_continuity(self):
        before = view(LISTEN,OK)
        self.assertTrue(retained(before,view(LISTEN,OK)))
        self.assertTrue(retained(before,view(LISTEN,TAIL)))
        self.assertFalse(retained(before,view(LISTEN,OTHER)))
        self.assertFalse(retained(before,view(LISTEN,OK,OTHER)))
        self.assertFalse(retained(before,view(LISTEN,OK.replace("32","33"))))
        self.assertFalse(retained(before,view(LISTEN,OK.replace("5c","5d"))))

    def test_delivery_tails(self):
        before = view(LISTEN,OK)
        for state in ("FIN-WAIT-1","FIN-WAIT-2","LAST-ACK","CLOSING"):
            raw = f"{LISTEN}\n{state} 0 640 {PEER} ino:0"
            for suffix in (""," sk:5c"):
                pending = during(raw+suffix,VIP,1234,before)
                self.assertEqual(pending,before)
                done = during(LISTEN+"\n"+TAIL,VIP,1234,pending)
                self.assertEqual(done,{})
                with self.assertRaises(ValueError):
                    during(raw+suffix,VIP,1234,done)
            for bad in (raw+" sk:5d",raw+" sk:0",raw+" sk:5c sk:5c",
                        raw.replace("ino:0","ino:33"),raw.replace("44000","44001"),
                        raw+" "+OWNER.replace("1234","9999"),raw+"\n"+OK):
                with self.assertRaises(ValueError):
                    during(bad,VIP,1234,before)

    def test_live_and_half_closed(self):
        before = view(LISTEN,OK)
        for state in ("ESTAB","CLOSE-WAIT"):
            row = OK.replace("ESTAB",state)
            self.assertEqual(during(LISTEN+"\n"+row,VIP,1234,before),before)
            for old,new in (("1234","1235"),("ino:32","ino:0"),("sk:5c","sk:5d"),
                            ("44000","44005"),("sent:25","sent:0"),(state,"SYN-RECV")):
                with self.assertRaises(ValueError):
                    during(LISTEN+"\n"+row.replace(old,new),VIP,1234,before)


if __name__ == "__main__":
    unittest.main()
