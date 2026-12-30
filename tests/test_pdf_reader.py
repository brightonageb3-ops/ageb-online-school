"""Reader tests use locally generated synthetic PDFs, never production records."""
from io import BytesIO
import unittest
import test_digital_library as dl
import test_live_companion as lc
import test_school_partnerships as sp
from test_school import app, db, Classroom


def sample_pdf():
    stream = b"BT /F1 16 Tf 20 100 Td (Synthetic notes) Tj ET"
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Count 2 /Kids [3 0 R 4 0 R] >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 200 150] /Resources << /Font << /F1 6 0 R >> >> /Contents 5 0 R /Annots [7 0 R] >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 200 150] /Resources << /Font << /F1 6 0 R >> >> /Contents 5 0 R >>",
        b"<< /Length "+str(len(stream)).encode()+b" >>\nstream\n"+stream+b"\nendstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        b"<< /Type /Annot /Subtype /Link /Rect [10 90 190 120] /A << /S /URI /URI (https://example.org/learning) >> >>",
    ]
    pdf = b"%PDF-1.4\n"
    offsets = [0]
    for n, obj in enumerate(objects, 1):
        offsets.append(len(pdf))
        pdf += f"{n} 0 obj\n".encode()+obj+b"\nendobj\n"
    xref = len(pdf)
    pdf += f"xref\n0 {len(offsets)}\n0000000000 65535 f \n".encode()
    for offset in offsets[1:]:
        pdf += f"{offset:010d} 00000 n \n".encode()
    pdf += f"trailer\n<< /Size {len(offsets)} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF".encode()
    return pdf


class ReaderTests(unittest.TestCase):
    setUp=dl.DigitalLibraryTest.setUp
    tearDown=dl.DigitalLibraryTest.tearDown
    csrf=dl.DigitalLibraryTest.csrf
    post=dl.DigitalLibraryTest.post
    login=dl.DigitalLibraryTest.login
    setup_rooms=dl.DigitalLibraryTest.setup_rooms
    publish=dl.DigitalLibraryTest.publish
    m=dl.DigitalLibraryTest.m

    def test_school_reader_pages_and_permissions(self):
        self.setup_rooms()
        self.login("admin")
        shared=self.publish("school","Reader school PDF",pdf=(BytesIO(sample_pdf()),"notes.pdf"))
        self.login("teacher")
        private=self.publish(self.rid,"Reader classroom PDF",pdf=(BytesIO(sample_pdf()),"notes.pdf"))
        for who in ("admin","teacher","learner"):
            self.login(who)
            for iid in (shared, private):
                url=f"/library/{iid}/read"
                result=self.c.get(url)
                self.assertEqual(result.status_code,200)
                self.assertIn(b"data:image/jpeg;base64,",result.data)
                self.assertIn(b"Synthetic notes",result.data)
                self.assertIn(b"https://example.org/learning",result.data)
                self.assertIn(b"no-store",result.headers["Cache-Control"].encode())
                self.assertEqual(result.headers["X-Robots-Tag"],"noindex")
                self.assertEqual(result.headers["X-Frame-Options"],"DENY")
                self.assertEqual(self.c.get(url+"?page=2").status_code,200)
                self.assertEqual(self.c.get(url+"?page=3").status_code,404)
                self.assertEqual(self.c.get(url+"?page=-1").status_code,400)
                original=self.c.get(f"/library/{iid}/original")
                self.assertEqual(original.data,sample_pdf())
                self.assertIn("inline",original.headers["Content-Disposition"])
                self.assertIn("attachment",self.c.get(f"/library/{iid}/download").headers["Content-Disposition"])
        for who in ("other","second","parent"):
            self.login(who)
            self.assertEqual(self.c.get(f"/library/{private}/read").status_code,403)
            self.assertEqual(self.c.get(f"/library/{private}/original").status_code,403)
        self.login("teacher")
        self.post(f"/library/{private}/archive",{},"/library")
        self.login("learner")
        self.assertEqual(self.c.get(f"/library/{private}/read").status_code,404)
        self.assertEqual(app.test_client().get(f"/library/{shared}/read").status_code,302)

    def test_corrupt_and_classroom_reader(self):
        self.setup_rooms()
        self.login("teacher")
        bad=self.publish(self.rid,"Broken PDF")
        self.assertEqual(self.c.get(f"/library/{bad}/read").status_code,422)
        self.assertIn(b"could not be displayed",self.c.get(f"/library/{bad}/read").data)
        self.post(f"/classrooms/{self.rid}/lesson",dict(title="Class notes",notes="",
            pdf=(BytesIO(sample_pdf()),"notes.pdf")),f"/classrooms/{self.rid}")
        lid=self.m["Lesson"].query.one().id
        self.login("learner")
        self.assertEqual(self.c.get(f"/lessons/{lid}/read").status_code,200)
        self.assertEqual(self.c.get(f"/lessons/{lid}/original").data,sample_pdf())
        self.login("second")
        self.assertEqual(self.c.get(f"/lessons/{lid}/read").status_code,403)


class LiveShareTests(unittest.TestCase):
    setUp=lc.CompanionTest.setUp
    tearDown=lc.CompanionTest.tearDown
    csrf=lc.CompanionTest.csrf
    post=lc.CompanionTest.post
    login=lc.CompanionTest.login
    start=lc.CompanionTest.start
    action=lc.CompanionTest.action

    def test_share_scoped_resources_and_preserve_notes(self):
        self.start()
        rid=Classroom.query.one().id
        Item=self.models["LibraryItem"]
        hidden_room=Classroom(name="Hidden",subject="Science",level="Primary",created_by_id=self.ids["other"])
        db.session.add(hidden_room)
        db.session.flush()
        items=[Item(owner_id=self.ids["admin"],room_id=room,title=title,category="Maths",
                    description="",filename="notes.pdf",pdf=sample_pdf(),archived=archived)
               for room,title,archived in ((None,"School shared",False),(rid,"Class shared",False),
                    (hidden_room.id,"Private elsewhere",False),(rid,"Archived PDF",True))]
        db.session.add_all(items);db.session.commit()
        shared,own,hidden,archived=[i.id for i in items]
        self.action("publish",board="Fractions lesson",revision=0)
        self.action("share_library",item_id=shared)
        self.action("share_library",item_id=own)
        self.action("share_library",item_id=own)
        self.action("share_library",404,item_id=hidden)
        self.action("share_library",404,item_id=archived)
        state=self.c.get(self.state).json
        self.assertIn("Fractions lesson",state["board"])
        self.assertEqual(state["revision"],3)
        self.assertEqual([x["title"] for x in state["resources"]],["School shared","Class shared"])
        self.login("learner")
        self.assertIn(b"Read School shared",self.c.get(self.page).data)
        self.action("share_library",403,item_id=shared)
        self.assertEqual(self.c.get(f"/library/{shared}/read").status_code,200)
        self.login("second")
        self.assertEqual(self.c.get(self.state).status_code,403)
        self.login("teacher")
        self.post(f"/library/{own}/archive",{},"/library")
        self.assertEqual([x["title"] for x in self.c.get(self.state).json["resources"]],["School shared"])
        self.post(self.room+"/live/end",{},self.room)
        self.assertFalse(self.c.get(self.state).json["open"])

class PartnerReaderTests(unittest.TestCase):
    setUp=sp.PartnershipTest.setUp
    tearDown=sp.PartnershipTest.tearDown
    csrf=sp.PartnershipTest.csrf
    post=sp.PartnershipTest.post
    login=sp.PartnershipTest.login
    school=sp.PartnershipTest.school
    member=sp.PartnershipTest.member
    sign=sp.PartnershipTest.sign
    lesson=sp.PartnershipTest.lesson
    m=sp.PartnershipTest.m

    def test_partner_reader_respects_grant_and_grade(self):
        a,b=self.school(),self.school("Beta")
        self.member(a,"Alpha Learner")
        self.member(a,"Alpha Teacher",role="teacher")
        self.member(a,"Wrong Grade",grade="P5")
        self.member(b,"Beta Learner")
        self.login("admin")
        lid=self.lesson(a,pdf=(BytesIO(sample_pdf()),"lesson.pdf"))
        path=f"/partners/lessons/{lid}"
        for who in ("Alpha Learner","Alpha Teacher"):
            self.sign(who)
            self.assertEqual(self.c.get(path+"/read").status_code,200)
            self.assertEqual(self.c.get(path+"/original").data,sample_pdf())
        for who in ("Wrong Grade","Beta Learner"):
            self.sign(who)
            self.assertEqual(self.c.get(path+"/read").status_code,404)
            self.assertEqual(self.c.get(path+"/original").status_code,404)
        self.login("admin")
        self.post(f"/admin/partnerships/lessons/{lid}/access",dict(action="revoke",school_id=a,confirm="yes"),path)
        self.sign("Alpha Learner")
        self.assertEqual(self.c.get(path+"/read").status_code,404)
