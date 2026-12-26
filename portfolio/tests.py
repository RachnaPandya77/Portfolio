import io
import shutil
import tempfile
from pathlib import Path

from django.contrib.auth.models import User
from django.test import Client, TestCase, override_settings
from PIL import Image

from .models import File, Item, Project, SiteText


class SiteTestCase(TestCase):
    def setUp(self):
        self.folder = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.folder)
        (self.folder / 'media').mkdir()
        changed = override_settings(DATA_DIR=self.folder, MEDIA_ROOT=self.folder / 'media')
        changed.enable()
        self.addCleanup(changed.disable)

    def call(self, action, data=None, client=None, **params):
        response = (client or self.client).post(f'/api/{action}', data or {}, content_type='application/json', query_params=params)
        return response.status_code, response.json()

    def make_film(self, title, published=True, **fields):
        film = Item.objects.create(kind='film', title=title, slug=Item.free_slug(title), published=published, **fields)
        File.objects.create(item=film, path=f'{film.slug}.mp4', width=3840, height=2160, bytes=1000, duration=65, fps=25, codec='avc1.640033')
        return film


class PagesTest(SiteTestCase):
    def test_pages_open_with_and_without_films(self):
        for _ in range(2):
            for page in ('/', '/work', '/about', '/service', '/contact', '/admin'):
                self.assertEqual(self.client.get(page).status_code, 200, page)
            self.make_film('Asha & Rohan', category='Wedding film', year='2026')

    def test_only_published_work_is_public(self):
        self.make_film('Shown')
        self.make_film('Draft', published=False)
        page = self.client.get('/work').content.decode()
        self.assertIn('Shown', page)
        self.assertNotIn('Draft', page)

    def test_text_is_escaped(self):
        self.make_film('<script>alert(1)</script>')
        for page in ('/', '/work'):
            self.assertNotIn('<script>alert(1)', self.client.get(page).content.decode())

    def test_project_page(self):
        project = Project.objects.create(title='Wedding', slug='wedding', published=True)
        self.assertEqual(self.client.get('/project?name=wedding').status_code, 404)
        self.make_film('Haldi', project=project)
        self.assertContains(self.client.get('/project?name=wedding'), 'Haldi')

    def test_media_answers_byte_ranges(self):
        (self.folder / 'media' / 'a.mp4').write_bytes(b'0123456789')
        for asked, status, body in (('bytes=2-4', 206, b'234'), ('bytes=7-', 206, b'789'), ('bytes=-2', 206, b'89'), ('bytes=20-', 416, b''), ('', 200, b'0123456789')):
            response = self.client.get('/media/a.mp4', headers={'Range': asked})
            self.assertEqual((response.status_code, response.getvalue()), (status, body), asked)
        self.assertEqual(self.client.get('/media/missing.mp4').status_code, 404)


class LoginTest(SiteTestCase):
    def test_setup_needs_the_code_and_works_once(self):
        self.client.get('/admin')
        owner = {'username': 'harsh', 'password': 'a-long-password'}
        self.assertEqual(self.call('setup', owner | {'code': 'WRONG'})[0], 422)
        code = (self.folder / 'setup-code.txt').read_text()
        self.assertEqual(self.call('setup', owner | {'code': code})[0], 200)
        self.assertTrue(User.objects.get().is_superuser)
        self.assertEqual(self.call('setup', owner | {'code': code})[0], 422)

    def test_admin_actions_need_a_login_and_a_csrf_token(self):
        self.assertEqual(self.call('overview')[0], 401)
        User.objects.create_superuser('harsh', password='a-long-password')
        strict = Client(enforce_csrf_checks=True)
        strict.login(username='harsh', password='a-long-password')
        self.assertEqual(self.call('overview', client=strict)[0], 403)

    def test_repeated_wrong_passwords_are_stopped(self):
        User.objects.create_superuser('harsh', password='a-long-password')
        for _ in range(6):
            self.call('login', {'username': 'harsh', 'password': 'wrong'})
        status, answer = self.call('login', {'username': 'harsh', 'password': 'a-long-password'})
        self.assertEqual(status, 422)
        self.assertIn('Too many attempts', answer['error'])

    def test_invited_admin(self):
        self.client.force_login(User.objects.create_superuser('harsh', password='a-long-password'))
        invite = self.call('admin_add', {'username': 'editor'})[1]['invite']
        editor = Client()
        self.assertEqual(self.call('accept_invite', {'invite': invite, 'password': 'another-password'}, editor)[0], 200)
        self.assertEqual(self.call('overview', client=editor)[0], 200)
        self.assertEqual(self.call('admin_add', {'username': 'friend'}, editor)[0], 403)
        self.assertEqual(self.call('accept_invite', {'invite': invite, 'password': 'another-password'}, Client())[0], 422)
        self.call('admin_remove', {'id': User.objects.get(username='editor').id})
        self.assertEqual(self.call('overview', client=editor)[0], 401)


class UploadTest(SiteTestCase):
    def setUp(self):
        super().setUp()
        self.client.force_login(User.objects.create_superuser('harsh', password='a-long-password'))

    def send(self, body, **finish):
        upload = self.call('upload_start', {'name': 'My_photo.jpg', 'size': len(body), 'fingerprint': 'x'})[1]
        half = len(body) // 2
        for offset, end in ((0, half), (0, half), (half, len(body))):
            response = self.client.post('/api/upload_chunk', body[offset:end], content_type='application/octet-stream', query_params={'id': upload['id'], 'offset': offset})
            # The repeated first piece is not added twice.
            self.assertEqual(response.json(), {'offset': end})
        return self.call('upload_finish', {'id': upload['id'], **finish})

    def photo(self, width, height, kind='JPEG', **options):
        out = io.BytesIO()
        Image.new('RGB', (width, height)).save(out, kind, **options)
        return out.getvalue()

    def test_photo_is_stored_byte_for_byte(self):
        turned = Image.Exif()
        turned[0x0112] = 6
        body = self.photo(3840, 2160, exif=turned)
        self.assertEqual(self.send(body, kind='photo')[0], 200)
        file = File.objects.get()
        self.assertEqual((file.width, file.height, file.item.title), (2160, 3840, 'My photo'))
        self.assertEqual((self.folder / 'media' / file.path.name).read_bytes(), body)
        self.call('delete', {'id': file.item_id})
        self.assertEqual(list((self.folder / 'media').iterdir()), [])

    def test_camera_photo_with_a_second_picture(self):
        body = self.photo(3840, 2160, 'MPO', save_all=True, append_images=[Image.new('RGB', (640, 360))])
        self.assertEqual(self.send(body, kind='photo')[0], 200)

    def test_small_photos_and_other_files_are_refused(self):
        for body in (self.photo(1920, 1080), b'not a picture'):
            self.assertEqual(self.send(body, kind='photo')[0], 422)
        self.assertEqual(self.send(b'not a film')[0], 422)
        self.assertFalse(File.objects.exists())

    def test_stills_of_every_type(self):
        film = self.make_film('Film')
        for kind in ('JPEG', 'PNG', 'WEBP', 'AVIF'):
            response = self.client.post('/api/image', self.photo(320, 180, kind), content_type='application/octet-stream', query_params={'item': film.id, 'role': 'frame', 'index': 3})
            self.assertEqual(response.status_code, 200, kind)
        film.refresh_from_db()
        self.assertEqual([bool(name) for name in film.frames], [index == 3 for index in range(12)])
        # Each new still replaced the one before.
        self.assertEqual(len(list((self.folder / 'media').iterdir())), 1)

    def test_text_and_details_are_saved(self):
        self.call('site_text', {'about': 'One\r\n\r\nTwo'})
        self.assertEqual(SiteText.load().about, 'One\n\nTwo')
        film = self.make_film('Film')
        self.assertEqual(self.call('item', {'id': film.id, 'title': ''})[0], 422)
        self.call('item', {'id': film.id, 'title': 'New', 'cover_title': 'top', 'published': False})
        film.refresh_from_db()
        self.assertEqual((film.title, film.cover_title, film.published), ('New', 'top', False))
