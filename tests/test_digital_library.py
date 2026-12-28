"""Synthetic Stage 20G catalogue, privacy, file and lifecycle tests."""
import unittest
from io import BytesIO
import test_school
from test_school import app,db,User,Classroom

class DigitalLibraryTest(unittest.TestCase):
    setUp=test_school.SchoolTest.setUp
    tearDown=test_school.SchoolTest.tearDown
    csrf=test_school.SchoolTest.csrf
    post=test_school.SchoolTest.post
    login=test_school.SchoolTest.login

    @property
    def m(self): return app.extensions["ageb_models"]

    def setup_rooms(self):
        own=Classroom(name="P4 maths",subject="Mathematics",level="Primary",created_by_id=self.ids["teacher"])
        private=Classroom(name="P5 science",subject="Secret science",level="Primary",created_by_id=self.ids["other"])
        db.session.add_all([own,private]);db.session.flush()
        self.rid,self.hidden=own.id,private.id
        db.session.add_all([self.m["RoomClass"](room_id=own.id,grade="P4"),self.m["RoomClass"](room_id=private.id,grade="P5"),
                            self.m["Enrollment"](room_id=own.id,learner_id=self.ids["learner"])])
        db.session.commit()

    def publish(self,room,title,category="Mathematics",kind="notes",topic="Fractions",status=302,**kwargs):
        fields=dict(room_id=str(room),title=title,category=category,resource_type=kind,topic=topic,description="Synthetic notes",authorised="yes",pdf=(BytesIO(b"%PDF-1.4\nexample"),"notes.pdf"))
        fields.update(kwargs)
        self.post("/library/publish",fields,"/library",status)
        if status==302: return self.m["LibraryItem"].query.filter_by(title=title).one().id

    def test_scoped_filters_and_legacy_pdf(self):
        self.setup_rooms()
        self.login("teacher")
        iid=self.publish(self.rid,"Fractions guide",kind="revision")
        self.login("other")
        hidden=self.publish(self.hidden,"Private secret title",category="Private hidden category",topic="Private hidden topic")
        self.login("admin")
        shared=self.publish("school","School reference","General",kind="reference")
        legacy=self.m["LibraryItem"](owner_id=self.ids["admin"],room_id=self.rid,title="Legacy PDF",category="Maths",description="old",filename="old.pdf",pdf=b"%PDF-1.4\nold")
        db.session.add(legacy);db.session.commit();lid=legacy.id
        self.login("learner")
        page=self.c.get("/library").data
        for name in (b"Fractions guide",b"School reference",b"Legacy PDF"): self.assertIn(name,page)
        for secret in (b"Private secret title",b"Private hidden category",b"Private hidden topic",b"P5 science"): self.assertNotIn(secret,page)
        self.assertIn(b"Fractions guide",self.c.get("/library?grade=P4&type=revision&q=Mathematics").data)
        self.assertNotIn(b"School reference",self.c.get("/library?grade=P4").data)
        self.assertIn(b"Legacy PDF",self.c.get("/library?type=other").data)
        self.assertNotIn(b"Fractions guide",self.c.get("/library?q=%25").data)
        self.assertEqual(self.c.get(f"/library?room={self.hidden}").status_code,403)
        self.assertEqual(self.c.get(f"/library/{hidden}/download").status_code,403)
        result=self.c.get(f"/library/{lid}/download");self.assertEqual(result.data,b"%PDF-1.4\nold")
        self.assertIn("no-store",result.headers["Cache-Control"]);self.assertIn("attachment",result.headers["Content-Disposition"])
        self.assertEqual(self.c.get(f"/library/{shared}/download").status_code,200)
        self.assertIn(b"Class library",self.c.get(f"/classrooms/{self.rid}").data)

    def test_upload_validation_and_metadata_edit(self):
        self.setup_rooms()
        self.login("teacher")
        self.publish("school","Forbidden",status=400)
        self.publish(self.hidden,"Forbidden",status=403)
        self.publish(self.rid,"Wrong type",kind="invalid",status=400)
        self.publish(self.rid,"Unapproved upload",status=400,authorised="")
        self.publish(self.rid,"Not a PDF",status=400,pdf=(BytesIO(b"not a pdf"),"fake.pdf"))
        self.publish(self.rid,"Too large",status=400,pdf=(BytesIO(b"%PDF-"+b"x"*(5*1024*1024)),"large.pdf"))
        iid=self.publish(self.rid,"Original title")
        url=f"/library/{iid}/edit"
        self.login("other");self.assertEqual(self.c.get(url).status_code,403)
        self.post(url,dict(title="Changed"),status=403)
        self.login("teacher")
        self.assertEqual(self.c.get(url).status_code,200)
        self.post(url,dict(title="Edited title",category="Maths",resource_type="worksheet",topic="Numbers",description="Updated",room_id=self.hidden),url)
        item=db.session.get(self.m["LibraryItem"],iid)
        self.assertEqual(item.room_id,self.rid);self.assertEqual(item.pdf,b"%PDF-1.4\nexample")
        self.assertEqual(db.session.get(self.m["LibraryDetails"],iid).resource_type,"worksheet")
        self.login("learner");self.assertIn(b"Edited title",self.c.get("/library?type=worksheet&q=Numbers").data)
        self.assertEqual(self.c.get(url).status_code,403)

    def test_saved_private_and_revoked(self):
        self.setup_rooms()
        self.login("teacher");iid=self.publish(self.rid,"Saved maths")
        self.login("learner")
        path=f"/library/{iid}/save"
        self.post(path,dict(action="save"),"/library");self.post(path,dict(action="save"),"/library")
        self.assertEqual(self.m["LibrarySaved"].query.count(),1)
        self.assertIn(b"Saved maths",self.c.get("/library?view=saved").data)
        self.login("second")
        self.assertNotIn(b"Saved maths",self.c.get("/library?view=saved").data)
        self.post(path,dict(action="save"),status=403)
        self.login("parent");self.assertEqual(self.c.get("/library").status_code,403);self.post(path,dict(action="save"),status=403)
        self.login("teacher");self.post(f"/classrooms/{self.rid}/unenrol/{self.ids['learner']}",{},f"/classrooms/{self.rid}")
        self.login("learner");self.assertNotIn(b"Saved maths",self.c.get("/library?view=saved").data)
        self.assertEqual(self.c.get(f"/library/{iid}/download").status_code,403)
        self.login("admin");self.post(f"/admin/users/{self.ids['learner']}/disable",{})
        self.post(f"/admin/learners/{self.ids['learner']}/delete",dict(confirm="DELETE"))
        self.assertEqual(self.m["LibrarySaved"].query.count(),0)

    def test_archive_and_restore(self):
        self.setup_rooms()
        self.login("teacher");iid=self.publish(self.rid,"Archived maths")
        self.login("learner");self.post(f"/library/{iid}/save",dict(action="save"),"/library")
        self.login("teacher");self.post(f"/library/{iid}/archive",{},"/library")
        self.assertIn(b"Archived maths",self.c.get("/library?view=archived").data)
        self.login("learner");self.assertEqual(self.c.get("/library?view=archived").status_code,403)
        self.assertNotIn(b"Archived maths",self.c.get("/library?view=saved").data)
        self.assertEqual(self.c.get(f"/library/{iid}/download").status_code,404)
        self.login("other");self.assertNotIn(b"Archived maths",self.c.get("/library?view=archived").data)
        self.post(f"/library/{iid}/restore",dict(confirm="yes"),status=403)
        self.login("teacher");self.post(f"/library/{iid}/restore",{},status=400)
        self.post(f"/library/{iid}/restore",dict(confirm="yes"),"/library?view=archived")
        self.login("learner");self.assertIn(b"Archived maths",self.c.get("/library?view=saved").data)
        self.post(f"/library/{iid}/save",dict(action="remove",view="saved"),"/library?view=saved")
        self.assertNotIn(b"Archived maths",self.c.get("/library?view=saved").data)

    def test_pagination_and_access(self):
        self.setup_rooms()
        items=[self.m["LibraryItem"](owner_id=self.ids["teacher"],room_id=self.rid,title=f"Page test {i:02}",category="Maths",description="",filename="test.pdf",pdf=b"%PDF-1.4") for i in range(27)]
        db.session.add_all(items);db.session.commit()
        self.login("learner")
        page=self.c.get("/library?sort=title&q=Page+test").data
        self.assertIn(b"Page test 00",page);self.assertIn(b"Page 1 of 2",page);self.assertNotIn(b"Page test 26",page)
        self.assertIn(b"Page test 26",self.c.get("/library?sort=title&q=Page+test&page=2").data)
        self.assertEqual(self.c.get("/library?page=9000").status_code,404)
        self.assertEqual(self.c.get("/library?page=-1").status_code,400)
        self.assertEqual(self.c.get("/library?type=garbage").status_code,400)
        self.assertEqual(self.c.post(f"/library/{items[0].id}/save",data=dict(action="save")).status_code,400)
        anonymous=app.test_client();self.assertEqual(anonymous.get("/library").status_code,302)
