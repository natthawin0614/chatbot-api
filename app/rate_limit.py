'''
ใช้ Theading.Lock() เพื่อป้องกันการแย่งโควตาช่องสุดท้ายของ RateLimiter
'''
import threading
import time
'''
ใช้ Deque ที่เป็น 1 Dimensional Array มาเก็บ Queue ลำกับการทำงานของ Request ของแต่ละ Key เพื่อให้สามารถลบรายการที่หมดอายุออกจากหัวคิวได้อย่างรวดเร็ว
'''
from collections import deque
'''
สร้าง class Ratelimiter ที่ใช้ Lock เพื่อให้แน่ใจว่าจำนวนการใช้กับจำนวน Requests จะไม่เกิน limit ในช่วงเวลาที่กำหนด
'''
class RateLimiter:
    '''
    จำกัดจำนวนคำขอในช่วงเวลาที่กำหนด
    ตัวอย่าง: limit=2, interval=10.0 → รับได้ 2 คำขอในช่วง 10 วินาทีล่าสุด
    ใช้ Lock เพื่อให้แน่ใจว่าการตรวจสอบและเพิ่มคำขอจะไม่เกิด race condition ในหลายเธรด
    '''
    def __init__(self, limit: int, interval: float):
        '''
        limit: จำนวนคำขอสูงสุดที่อนุญาตในช่วงเวลาที่กำหนด
        interval: ช่วงเวลาที่กำหนด (วินาที)
        และเก็บ Requests ของแต่ละ key ใน dictionary ของ deque เหมือน Array ที่เก็บลำดับการทำงานไว้และเรียกใช้ตัวแรกก่อนและตัวสุดท้ายหลังสุด
        '''
        self.limit = limit
        self.interval = interval
        self._requests: dict[str, deque[float]] = {}
        '''
        ใช้ Lock เพื่อป้องกันการแย่งโควตาช่องสุดท้ายของ RateLimiter
        '''
        self._lock = threading.Lock()
        '''
        ดักตรวจสอบค่า limit และ interval ของแต่ละ Session ว่าต้องเป็นค่าบวกเท่านั้น
        '''
        if limit <= 0 or interval <= 0:
            raise ValueError("limit และ interval ต้องเป็นค่าบวก")

    def check_rate_limit(self, key:str) -> tuple[bool, float]:
        '''
        ตรวจสอบว่า key สามารถทำคำขอได้หรือไม่
        คืนค่า (อนุญาต, เวลาที่เหลือจนกว่าจะสามารถทำคำขอได้อีกครั้ง)
        '''
        with self._lock:
            '''
            ตรวจสอบจำนวนคำขอสำหรับ key ที่กำหนด
            ถ้า key ยังไม่มีใน dictionary ให้สร้าง deque ใหม่สำหรับ key นั้น
            ลบคำขอที่หมดอายุออกจากหัวคิว
            '''
            if key not in self._requests:
                self._requests[key] = deque()
            requests = self._requests[key]

            '''
            ตรวจสอบคำขอที่หมดอายุออกจากหัวคิว โดยใช้เวลาปัจจุบันจาก time.monotonic() เพื่อให้แน่ใจว่าการตรวจสอบและเพิ่มคำขอจะไม่เกิด race condition ในหลายเธรด
            '''
            current_time = time.monotonic()
            '''
            เช็คระยะเวลาของคำขอและลบคำขอที่หมดอายุออกจากหัวคิว
            '''
            while requests and current_time - requests[0] >= self.interval:
                requests.popleft()
            '''
            ตรวจสอบว่าจำนวนคำขอในช่วงเวลาที่กำหนดเกิน limit หรือไม่
            ถ้าเกิน limit คืนค่า False และเวลาที่เหลือจนกว่าจะสามารถทำคำขอได้อีกครั้ง
            ถ้าไม่เกิน limit เพิ่มคำขอปัจจุบันลงใน deque และคืนค่า True และ 0.0 วินาที
            '''
            if len(requests) >= self.limit:
                return False, self.interval - (current_time - requests[0])
            requests.append(current_time)
            return True, 0.0
'''
หลักการทำงานของ RateLimiter คือการใช้ Lock เพื่อให้แน่ใจว่าการตรวจสอบและเพิ่มคำขอจะไม่เกิด race condition
ในหลายเธรด และใช้ deque เพื่อเก็บลำดับการทำงานของ Request ของแต่ละ Key เพื่อให้สามารถลบรายการที่หมดอายุออกจากหัวคิว
ซึ่งจะทำงานคล้ายกับ Rate Limiter ของ OpenAI API ที่ใช้ Token Bucket Algorithm และ Sliding Window Algorithm
ที่ User แต่ละคนจะมีโควตาในการใช้งาน API ตามที่กำหนดไว้ในแต่ละช่วงเวลา
'''