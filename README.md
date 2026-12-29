# Load Image

รวมตัวดาวน์โหลดจาก `images` และตัวแปลจาก `translate-image-google` เป็น GUI เดียว โดยไม่ต้องใช้โฟลเดอร์ต้นฉบับขณะรัน

## เปิดใช้งานบน Windows

ดับเบิลคลิก `run-gui.bat` (ต้องมี Python พร้อม Tkinter) ครั้งแรกจะสร้าง venv และติดตั้ง dependencies

1. แท็บ **ดาวน์โหลดภาพ**: ใส่ Gallery URL เลือกปลายทาง แล้วเริ่มดาวน์โหลด รองรับ Cookie, เก็บลิงก์ และทำงานต่อจากไฟล์เดิม
2. กด **ส่งโฟลเดอร์ดาวน์โหลดไปแปล** หรือเลือกโฟลเดอร์รูปเองในแท็บแปลภาพ
3. แท็บ **แปลภาพด้วย Google**: เลือกปลายทาง รหัสภาษา (ค่าเริ่มต้น `th`) และเริ่มแปล ต้องมี Google Chrome และอินเทอร์เน็ต
4. ในแท็บแปลภาพ เลือก **บันทึกภาพแปลเป็น ZIP หลังจบงาน** เพื่อรวมภาพที่แปลสำเร็จไว้ในไฟล์ ZIP ข้างโฟลเดอร์ผลลัพธ์ เช่น `output/001.zip`
5. เปิด **แปลภาพอัตโนมัติหลังดาวน์โหลดเสร็จ** หากต้องการทำทั้งสองขั้นตอนต่อกัน ระบบใช้ค่าจากแท็บแปลภาพ ตัวเลือกเก็บลิงก์อย่างเดียวจะไม่เริ่มแปล

ค่าเริ่มต้นเก็บต้นฉบับใน `downloads` และภาพแปลใน `output` พร้อม `translation_results.json` หากเลือกโฟลเดอร์ย่อย เช่น `downloads/001` ระบบจะแปลไปยัง `output/001` ให้อัตโนมัติ หน้าต่างแสดง progress และ log แยกแต่ละงาน หยุดแปลจะรอภาพปัจจุบันก่อนปิด Chrome

## คำสั่ง

```powershell
python -m pip install -r requirements.txt
python gui.py
python scraper.py "https://example.com/gallery" -o downloads
python translate.py -i downloads -o output --target-lang th
python -m unittest test_scraper test_gui_service test_integration
```

สร้างโปรแกรม Windows ด้วย `build-windows.bat` ตัวโปรแกรมแต่ละรุ่นอยู่ใน `dist/LoadImage/app/<รุ่น>/` ส่วนไฟล์ผู้ใช้เก็บแยกจากตัวแอปที่ `Documents/LoadImage/downloads` และ `Documents/LoadImage/output` การ build ครั้งถัดไปจะเพิ่มโฟลเดอร์รุ่นใหม่โดยไม่ลบข้อมูลเหล่านี้ และไม่ต้องย้ายโฟลเดอร์ข้อมูลเมื่อนำตัวแอปไปไว้ตำแหน่งอื่น
