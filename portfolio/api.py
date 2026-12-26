"""Everything the admin page saves. Each function below answers one request, at /api/<its name>."""
import hashlib
import json
import logging
import math
import re
import secrets
from datetime import timedelta
from pathlib import Path

from django.conf import settings
from django.contrib.auth import authenticate, get_user_model, login as sign_in, logout as sign_out, update_session_auth_hash
from django.core.files.base import ContentFile
from django.core.files.storage import default_storage
from django.db import transaction
from django.db.models import Min
from django.http import JsonResponse
from django.utils import timezone
from django.views.decorators.cache import never_cache
from PIL import Image, UnidentifiedImageError

from . import mp4
from .errors import UserError
from .models import FRAME_COUNT, File, Invite, Item, LoginFailure, Project, SiteText, Upload

User = get_user_model()
log = logging.getLogger(__name__)

# Camera JPEGs that carry a second picture open as MPO.
PHOTO_TYPES = {'JPEG': 'jpg', 'MPO': 'jpg', 'PNG': 'png', 'WEBP': 'webp', 'AVIF': 'avif'}
# Only the size is read here, never the pixels, so large photos are safe.
Image.MAX_IMAGE_PIXELS = None

STORAGE_FULL = 'The hosting storage may be full. Free some space and try again.'


class Refused(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


def fail(status, message):
    return JsonResponse({'error': message}, status=status)


def csrf_failure(request, reason=''):
    return fail(403, 'This page has expired. Reload it and try again.')


@never_cache
def handle(request, action):
    if request.method != 'POST':
        return fail(405, 'Use POST.')
    function = OPEN.get(action) or PRIVATE.get(action)
    if not function:
        return fail(404, 'Unknown action.')
    if action in PRIVATE and not request.user.is_authenticated:
        return fail(401, 'You have been signed out. Sign in again.')
    request.data = {}
    try:
        if request.content_type == 'application/json':
            request.data = json.loads(request.body or b'{}')
            if not isinstance(request.data, dict):
                raise ValueError
        return JsonResponse(function(request) or {'ok': True})
    except Refused as error:
        return fail(error.status, str(error))
    except UserError as error:
        return fail(422, str(error))
    except ValueError:
        log.exception('Bad request to %s', action)
        return fail(400, 'That request could not be read.')
    except Exception:
        log.exception('Error in %s', action)
        return fail(500, 'Something went wrong on the server. Try again.')


def text(request, key, limit=200):
    value = request.data.get(key)
    return value.strip()[:limit] if isinstance(value, str) else ''


def number(value):
    """An id or amount from the page, or 0 if there is none."""
    return int(value or 0)


# --- Login ------------------------------------------------------------------


def has_owner():
    return User.objects.filter(is_superuser=True).exists()


def setup_code():
    """One-time code that proves the person creating the first admin login controls the hosting files."""
    file = settings.DATA_DIR / 'setup-code.txt'
    if not file.exists():
        code = secrets.token_hex(6).upper()
        file.write_text('-'.join(code[at:at + 4] for at in range(0, 12, 4)) + '\n')
        file.chmod(0o600)
    return file.read_text().strip()


def address(request):
    # The hosting's web server puts the visitor's address last in this header.
    forwarded = request.headers.get('X-Forwarded-For', '') if settings.LIVE else ''
    return (forwarded.split(',')[-1].strip() or request.META.get('REMOTE_ADDR', ''))[:60]


def throttle(request):
    LoginFailure.objects.filter(at__lt=timezone.now() - timedelta(minutes=15)).delete()
    if LoginFailure.objects.filter(address=address(request)).count() >= 6:
        raise UserError('Too many attempts. Wait 15 minutes and try again.')


def refuse_login(request, message):
    LoginFailure.objects.create(address=address(request))
    raise UserError(message)


def given_password(request, key='password'):
    value = request.data.get(key)
    return value if isinstance(value, str) else ''


def new_password(request):
    password = given_password(request)
    if len(password) < 10:
        raise UserError('Use a password of at least 10 characters.')
    return password


def new_username(request):
    username = text(request, 'username')
    if not re.fullmatch(r'[\w.@-]{3,60}', username):
        raise UserError('Use 3 to 60 letters, numbers, dots or dashes for the username.')
    if User.objects.filter(username__iexact=username).exists():
        raise UserError('That username is already taken.')
    return username


def setup(request):
    if has_owner():
        raise UserError('The admin login already exists.')
    throttle(request)
    if not secrets.compare_digest(setup_code().encode(), text(request, 'code').upper().encode()):
        refuse_login(request, 'That setup code is not right.')
    username, password = new_username(request), new_password(request)
    with transaction.atomic():
        if has_owner():
            raise UserError('The admin login already exists.')
        owner = User.objects.create_superuser(username, password=password)
    (settings.DATA_DIR / 'setup-code.txt').unlink(missing_ok=True)
    sign_in(request, owner)


def login(request):
    throttle(request)
    username = text(request, 'username', 60)
    known = User.objects.filter(username__iexact=username).first()
    user = authenticate(request, username=known.username if known else username, password=given_password(request))
    if not user:
        refuse_login(request, 'Wrong username or password.')
    sign_in(request, user)


def logout(request):
    sign_out(request)


def password(request):
    throttle(request)
    if not request.user.check_password(given_password(request, 'current')):
        refuse_login(request, 'The current password is not right.')
    save_password(request, request.user)
    # The other sessions of this admin are signed out, but not this one.
    update_session_auth_hash(request, request.user)


def save_password(request, user):
    user.set_password(new_password(request))
    user.save(update_fields=['password'])


# --- Other admins -----------------------------------------------------------


def only_owner(request):
    if not request.user.is_superuser:
        raise Refused(403, 'Only the owner can manage admins.')


def hash_token(token):
    return hashlib.sha256(token.encode()).hexdigest()


def make_invite(user):
    token = secrets.token_hex(24)
    Invite.objects.update_or_create(user=user, defaults={'token_hash': hash_token(token), 'expires_at': timezone.now() + timedelta(days=7)})
    return {'invite': token}


def admin_add(request):
    only_owner(request)
    # Without a password nobody can sign in until the invite is accepted.
    return make_invite(User.objects.create_user(new_username(request)))


def admin_invite(request):
    only_owner(request)
    user = User.objects.filter(id=number(request.data.get('id')), is_superuser=False).first()
    if not user:
        raise UserError('That admin no longer exists.')
    return make_invite(user)


def admin_remove(request):
    only_owner(request)
    User.objects.filter(id=number(request.data.get('id')), is_superuser=False).delete()


def accept_invite(request):
    throttle(request)
    invite = Invite.objects.filter(token_hash=hash_token(text(request, 'invite')), expires_at__gt=timezone.now()).first()
    if not invite:
        refuse_login(request, 'This link has been used or has expired. Ask the owner for a new one.')
    with transaction.atomic():
        save_password(request, invite.user)
        invite.delete()
    sign_in(request, invite.user)


# --- Overview ---------------------------------------------------------------


def work_fields(work):
    return {
        'id': work.id,
        'title': work.title,
        'category': work.category,
        'place': work.place,
        'year': work.year,
        'credit': work.credit,
        'description': work.description,
        'published': work.published,
        'cover': work.cover.url if work.cover else '',
    }


def item_fields(item):
    return work_fields(item) | {
        'kind': item.kind,
        'project_id': item.project_id,
        'cover_title': item.cover_title,
        'preview': item.preview.url if item.preview else '',
        'files': [
            {'id': file.id, 'path': file.path.url, 'width': file.width, 'height': file.height, 'bytes': file.bytes, 'codec': file.codec}
            for file in item.versions
        ],
    }


def overview(request):
    used = sum(file.stat().st_size for folder in (settings.MEDIA_ROOT, settings.DATA_DIR) for file in Path(folder).iterdir() if file.is_file())
    admins = User.objects.order_by('-is_superuser', 'username') if request.user.is_superuser else []
    site = SiteText.load()
    return {
        'admins': [{'id': user.id, 'username': user.username, 'is_owner': user.is_superuser, 'joined': user.has_usable_password()} for user in admins],
        'projects': [work_fields(project) for project in Project.objects.all()],
        'films': [item_fields(film) for film in Item.listing('film', published_only=False)],
        'photos': [item_fields(photo) for photo in Item.listing('photo', published_only=False)],
        'settings': {field: getattr(site, field) for field in SiteText.FIELDS},
        'used': used,
        'plan_gb': settings.STORAGE_GB,
    }


def site_text(request):
    site = SiteText.load()
    for field in SiteText.FIELDS:
        if field in request.data:
            # Browsers send form text with Windows line endings.
            setattr(site, field, text(request, field, 4000).replace('\r\n', '\n'))
    site.save()


# --- Uploads ----------------------------------------------------------------


def check_film(film, size):
    """Says what to expect from a film before its gigabytes are sent."""
    minimum = settings.MIN_LONG_SIDE
    if not film['playable']:
        raise UserError(f'Browsers cannot play this format ({film["codec"]}). Export the film as H.264 or H.265 MP4 and upload that.')
    long_side = max(film['width'], film['height'])
    if long_side < minimum:
        raise UserError(f'This film is {film["width"]} × {film["height"]}. The site only takes 4K and above, so the long side must be at least {minimum} pixels.')
    notes = []
    if long_side > 4096:
        notes.append('Many phones and laptops cannot decode 8K. Add a 4K version of the same film too, and they will get that one.')
    elif not film['codec'].startswith('avc'):
        notes.append('Some browsers cannot play this format. Add an H.264 4K version too, so everyone can watch.')
    mbps = size * 8 / film['duration'] / 1e6 if film['duration'] else 0
    if mbps > 60:
        notes.append(f'This film needs a {math.ceil(mbps)} Mbps connection to play without pausing. A 4K export at 35 to 45 Mbps stays very sharp and starts faster.')
    return notes


def check_photo(path):
    kind, width, height = read_image(path, 'Use a JPG, PNG, WebP or AVIF photo.')
    minimum = settings.MIN_LONG_SIDE
    if max(width, height) < minimum:
        raise UserError(f'This photo is {width} × {height}. The site only takes 4K and above, so the long side must be at least {minimum} pixels.')
    return {'width': width, 'height': height}, PHOTO_TYPES[kind]


def read_image(source, complaint):
    try:
        with Image.open(source, formats=['JPEG', 'PNG', 'WEBP', 'AVIF']) as image:
            width, height = image.size
            # Cameras store upright photos sideways, with a note to turn them.
            if image.format in ('JPEG', 'MPO') and image.getexif().get(0x0112) in (5, 6, 7, 8):
                width, height = height, width
            return image.format, width, height
    except (UnidentifiedImageError, OSError, SyntaxError):
        raise UserError(complaint)


def inspect(request):
    film = mp4.read_index(request.body)
    return film | {'notes': check_film(film, number(request.GET.get('bytes')))}


def find_upload(upload_id):
    upload = Upload.objects.filter(id=upload_id).first()
    if not upload or not upload.part.exists():
        raise UserError('This upload no longer exists. Start it again.')
    return upload


def upload_start(request):
    """Begins an upload, or picks up the same file where it stopped."""
    # Unfinished uploads are kept for a week.
    for old in Upload.objects.filter(created_at__lt=timezone.now() - timedelta(days=7)):
        old.part.unlink(missing_ok=True)
        old.delete()

    size = number(request.data.get('size'))
    fingerprint = text(request, 'fingerprint')
    if size <= 0 or not fingerprint:
        raise UserError('This file is empty.')
    upload = Upload.objects.filter(fingerprint=fingerprint, size=size).first()
    if not upload:
        upload = Upload.objects.create(id=secrets.token_hex(16), fingerprint=fingerprint, name=text(request, 'name'), size=size)
    upload.part.touch()
    return {'id': upload.id, 'offset': upload.part.stat().st_size, 'chunk': settings.CHUNK_BYTES}


def upload_chunk(request):
    upload = find_upload(request.GET.get('id'))
    expected = number(request.META.get('CONTENT_LENGTH'))
    if expected > settings.CHUNK_BYTES:
        raise UserError('That piece of the upload is too large.')
    piece = request.read(expected)
    if len(piece) != expected:
        raise Refused(400, 'The connection dropped.')
    # The database lock keeps two pieces from being written at once.
    with transaction.atomic():
        have = upload.part.stat().st_size
        # A repeated or skipped piece is answered with the right place to go on from.
        if number(request.GET.get('offset')) != have:
            return {'offset': have}
        if have + expected > upload.size:
            raise UserError('This piece does not belong to the file. Start the upload again.')
        with open(upload.part, 'r+b') as part:
            try:
                part.seek(have)
                part.write(piece)
                part.flush()
            except OSError:
                part.truncate(have)
                raise UserError(STORAGE_FULL)
    return {'offset': have + expected}


def upload_finish(request):
    """Checks the finished file and moves it into place. The bytes are never re-encoded."""
    upload = find_upload(text(request, 'id'))
    if upload.part.stat().st_size != upload.size:
        raise UserError('The upload is not complete yet.')
    kind = Item.Kind.PHOTO if request.data.get('kind') == 'photo' else Item.Kind.FILM
    item_id = number(request.data.get('item'))
    item = Item.objects.filter(id=item_id, kind=Item.Kind.FILM).first()
    if item_id and not item:
        raise UserError('That film no longer exists.')

    try:
        if kind == Item.Kind.PHOTO:
            info, extension = check_photo(upload.part)
        else:
            info, extension = mp4.read_file(upload.part), 'mp4'
            check_film(info, upload.size)
            del info['playable']
    except UserError:
        upload.part.unlink()
        upload.delete()
        raise

    name = f'{upload.id}.{extension}'
    target = settings.MEDIA_ROOT / name
    upload.part.replace(target)
    target.chmod(0o644)
    with transaction.atomic():
        if not item:
            title = re.sub(r'[_\s]+', ' ', Path(upload.name).stem).strip()[:120] or 'Untitled'
            project = Project.objects.filter(id=number(request.data.get('project'))).first()
            # Work added to a project appears with the project, so it needs no separate publishing.
            item = Item.objects.create(kind=kind, slug=Item.free_slug(title), title=title, position=first_place(Item.objects.filter(kind=kind)), project=project, published=bool(project))
        File.objects.create(item=item, path=name, bytes=upload.size, **info)
        upload.delete()
    return {'item': item.id}


def first_place(works):
    lowest = works.aggregate(lowest=Min('position'))['lowest']
    return 0 if lowest is None else lowest - 1


def image(request):
    """Stores a still made in the admin's browser: cover, preview, timeline strip or scrub frame."""
    role = request.GET.get('role')
    if role not in ('project', 'frame', 'cover', 'preview', 'strip'):
        raise UserError('Unknown image.')
    index = number(request.GET.get('index'))
    if not 0 <= index < FRAME_COUNT:
        raise UserError('Unknown frame.')
    body = ContentFile(request.body)
    kind, width, _ = read_image(body, 'That image could not be read.')
    body.seek(0)
    try:
        name = default_storage.save(f'{secrets.token_hex(12)}.{PHOTO_TYPES[kind]}', body)
    except OSError:
        log.exception('Could not store an image')
        raise UserError(STORAGE_FULL)

    # Frames arrive one by one into the same list, so each change reads the newest row.
    with transaction.atomic():
        work = (Project if role == 'project' else Item).objects.filter(id=number(request.GET.get('item'))).first()
        if not work:
            old = name
        elif role == 'frame':
            work.frames = (work.frames + [''] * FRAME_COUNT)[:FRAME_COUNT]
            old, work.frames[index] = work.frames[index], name
            work.save(update_fields=['frames'])
        elif role == 'cover':
            old, work.cover, work.cover_width = work.cover.name, name, width
            work.save(update_fields=['cover', 'cover_width'])
        else:
            field = 'cover' if role == 'project' else role
            old = getattr(work, field).name
            setattr(work, field, name)
            work.save(update_fields=[field])
    remove_media(old)
    if not work:
        raise UserError('That item no longer exists.')
    return {'path': default_storage.url(name)}


def remove_media(*names):
    for name in filter(None, names):
        try:
            default_storage.delete(name)
        except OSError:
            # Windows keeps a file that someone is watching. It only takes up space.
            log.exception('Could not delete %s', name)


# --- Films, photos and projects ---------------------------------------------

DETAILS = {'title': 120, 'category': 60, 'place': 80, 'year': 20, 'credit': 200, 'description': 2000}


def save_details(request, work):
    """Saves the text fields and visibility that items and projects share."""
    for field, limit in DETAILS.items():
        if field in request.data:
            setattr(work, field, text(request, field, limit))
    if not work.title:
        raise UserError('Give it a title.')
    if 'published' in request.data:
        work.published = bool(request.data['published'])


def find(model, request):
    work = model.objects.filter(id=number(request.data.get('id'))).first()
    if not work:
        raise UserError('That item no longer exists.')
    return work


def item(request):
    with transaction.atomic():
        work = find(Item, request)
        save_details(request, work)
        if 'project_id' in request.data:
            work.project = Project.objects.filter(id=number(request.data['project_id'])).first()
        if request.data.get('cover_title') in Item.CoverTitle:
            work.cover_title = request.data['cover_title']
        work.save()


def project_add(request):
    title = text(request, 'title', 120)
    if not title:
        raise UserError('Give it a title.')
    return {'id': Project.objects.create(slug=Project.free_slug(title), title=title, position=first_place(Project.objects)).id}


def project(request):
    with transaction.atomic():
        work = find(Project, request)
        save_details(request, work)
        work.save()


def project_delete(request):
    """Removes a project. Its films and photos stay on the site."""
    work = find(Project, request)
    work.delete()
    remove_media(work.cover.name)


def order(request):
    model = Project if request.data.get('kind') == 'project' else Item
    with transaction.atomic():
        for position, work_id in enumerate(request.data.get('ids') or []):
            model.objects.filter(id=number(work_id)).update(position=position)


def delete(request):
    work = find(Item, request)
    names = [*(file.path.name for file in work.files.all()), *work.frames, work.cover.name, work.preview.name, work.strip.name]
    work.delete()
    remove_media(*names)


def delete_file(request):
    with transaction.atomic():
        file = File.objects.filter(id=number(request.data.get('id'))).first()
        if not file:
            return
        if file.item.files.count() < 2:
            raise UserError('This is the only version. Delete the whole film instead.')
        file.delete()
    remove_media(file.path.name)


OPEN = {function.__name__: function for function in (setup, login, accept_invite)}
PRIVATE = {function.__name__: function for function in (
    logout, password, overview, site_text, inspect, upload_start, upload_chunk, upload_finish, image,
    item, project_add, project, project_delete, admin_add, admin_invite, admin_remove, order, delete, delete_file,
)}
