import math
import re

from django.conf import settings
from django.core.files.storage import default_storage
from django.db import models
from django.db.models import Prefetch
from django.utils.text import slugify

FRAME_COUNT = 12


class SiteText(models.Model):
    """The words and contact details on the site. There is one row at most."""

    name = models.TextField(default='HarshPandya')
    role = models.TextField(blank=True, default='Video editor')
    intro = models.TextField(blank=True, default='Hours of wedding footage,\ncut down to the film you watch again.')
    invite = models.TextField(blank=True, default='Ready to create?')
    about = models.TextField(blank=True, default=(
        'An edit should feel like a beautiful film, not a record of the day.\n\n'
        'Harsh Pandya is a professional video editor. He takes hours of raw footage and finds the story already inside it: '
        'a look held a second too long, a laugh from the back row, the quiet just before the music starts.\n\n'
        'The rhythm of each cut follows the people in the frame. The colour holds one mood from the first shot to the last, '
        'and the sound carries you from one moment to the next.\n\n'
        'The finished piece is something you sit down to watch, with the lights off and the sound up.'
    ))
    services = models.TextField(blank=True, default=(
        'Wedding films\nThe whole celebration, cut into one film with its own beginning, middle and end.\n\n'
        'Teasers and trailers\nThe first look at a wedding, ready to share while the full film is being edited.\n\n'
        'Reels\nVertical cuts made for a phone screen, not cropped from the wide film.\n\n'
        'Colour grading\nOne look across every camera, from morning haldi to the late night dance floor.\n\n'
        'Sound and subtitles\nVows, speeches and songs balanced so the words are heard, with subtitles where they help.'
    ))
    email = models.TextField(blank=True, default='')
    phone = models.TextField(blank=True, default='')
    whatsapp = models.TextField(blank=True, default='')
    instagram = models.TextField(blank=True, default='')
    youtube = models.TextField(blank=True, default='')
    city = models.TextField(blank=True, default='')
    note = models.TextField(blank=True, default='')

    FIELDS = ['name', 'role', 'intro', 'invite', 'about', 'services', 'email', 'phone', 'whatsapp', 'instagram', 'youtube', 'city', 'note']

    @classmethod
    def load(cls):
        return cls.objects.first() or cls()

    @property
    def logo(self):
        """The name in two halves: the first is set in italics."""
        return re.split(r'\s+|(?<=[a-z])(?=[A-Z])', self.name, maxsplit=1)

    @property
    def contacts(self):
        """Contact details that have been filled in, by kind."""
        def profile(value, base):
            return value if re.match(r'https?://', value, re.I) else base + value.lstrip('@/')

        found = {
            'whatsapp': self.whatsapp and ('https://wa.me/' + re.sub(r'\D', '', self.whatsapp), self.whatsapp, 'WhatsApp'),
            'instagram': self.instagram and (profile(self.instagram, 'https://www.instagram.com/'), 'Instagram', 'Instagram'),
            'email': self.email and (f'mailto:{self.email}', self.email, 'Email'),
            'phone': self.phone and ('tel:' + re.sub(r'[^+\d]', '', self.phone), self.phone, 'Phone'),
            'youtube': self.youtube and (profile(self.youtube, 'https://www.youtube.com/@'), 'YouTube', 'YouTube'),
        }
        return {
            key: {'key': key, 'url': details[0], 'text': details[1], 'label': details[2], 'outside': details[0].startswith('http'), 'icon': f'portfolio/icons/{key}.svg'}
            for key, details in found.items() if details
        }

    @property
    def direct_contacts(self):
        """The details written out in the footer."""
        contacts = self.contacts
        return [contacts[key] for key in ('email', 'whatsapp', 'phone') if key in contacts]


class Work(models.Model):
    """What films, photos and projects have in common."""

    slug = models.CharField(max_length=60, unique=True)
    title = models.CharField(max_length=120)
    category = models.CharField(max_length=60, blank=True, default='')
    place = models.CharField(max_length=80, blank=True, default='')
    year = models.CharField(max_length=20, blank=True, default='')
    credit = models.CharField(max_length=200, blank=True, default='')
    description = models.TextField(blank=True, default='')
    cover = models.FileField(blank=True, default='')
    published = models.BooleanField(default=False)
    position = models.IntegerField(default=0)

    class Meta:
        abstract = True
        ordering = ['position', '-id']

    def __str__(self):
        return self.title

    @property
    def meta(self):
        return ', '.join(filter(None, [self.category, f'{self.place} {self.year}'.strip()]))

    @classmethod
    def free_slug(cls, title):
        base = slugify(title)[:50].strip('-') or 'work'
        slug, number = base, 2
        while cls.objects.filter(slug=slug).exists():
            slug, number = f'{base}-{number}', number + 1
        return slug


class Project(Work):
    def show(self, films, photos):
        """Picks this project's work out of lists that are already loaded."""
        self.films = [film for film in films if film.project_id == self.id]
        self.photos = [photo for photo in photos if photo.project_id == self.id]
        return bool(self.films or self.photos)

    @property
    def picture(self):
        """The cover chosen in the admin page, or the first film or photo."""
        first = (self.films or self.photos)[0]
        return self.cover or first.cover

    @property
    def contents(self):
        def count(number, word):
            return number and f'{number} {word}{"" if number == 1 else "s"}'
        return ', '.join(filter(None, [count(len(self.films), 'film'), count(len(self.photos), 'photo')]))


class Item(Work):
    """A film or a photo."""

    class Kind(models.TextChoices):
        FILM = 'film'
        PHOTO = 'photo'

    class CoverTitle(models.TextChoices):
        TOP = 'top'
        MIDDLE = 'middle'
        BOTTOM = 'bottom'
        NONE = 'none'

    project = models.ForeignKey(Project, null=True, blank=True, on_delete=models.SET_NULL, related_name='items')
    kind = models.CharField(max_length=5, choices=Kind)
    cover_title = models.CharField(max_length=6, choices=CoverTitle, default=CoverTitle.BOTTOM)
    cover_width = models.PositiveIntegerField(default=0)
    preview = models.FileField(blank=True, default='')
    strip = models.FileField(blank=True, default='')
    frames = models.JSONField(blank=True, default=list)
    created_at = models.DateTimeField(auto_now_add=True)

    @classmethod
    def listing(cls, kind, published_only=True):
        """Items of one kind in display order, each with its files, largest first."""
        items = cls.objects.filter(kind=kind).prefetch_related(Prefetch('files', to_attr='versions'))
        return [item for item in items.filter(published=True) if item.versions] if published_only else list(items)

    @property
    def file(self):
        """The largest version."""
        return self.versions[0]

    @property
    def srcset(self):
        if not self.preview or self.cover_width <= 1600:
            return ''
        return f'{self.preview.url} 1600w, {self.cover.url} {self.cover_width}w'

    @property
    def frame_urls(self):
        return [default_storage.url(name) for name in self.frames if name]

    @property
    def category_and_date(self):
        return ' • '.join(filter(None, [self.category, self.year]))

    @property
    def title_and_place(self):
        return ', '.join(filter(None, [self.title, self.place]))

    @property
    def cover_letters(self):
        """Letters in the longest line of the cover title, which is sized to span the cover."""
        length = len(self.title)
        longest_word = max(map(len, self.title.split()), default=0)
        return max(4, longest_word, math.ceil(length / 2) + 1 if length > 14 else length)

    @property
    def for_player(self):
        return {
            'slug': self.slug,
            'title': self.title,
            'meta': self.meta,
            'credit': self.credit,
            'description': self.description,
            'cover': self.cover.url if self.cover else '',
            'strip': self.strip.url if self.strip else '',
            'frames': self.frame_urls,
            'duration': self.file.duration,
            'files': [file.for_player for file in self.versions],
        }


class File(models.Model):
    """One uploaded original. A film can have several, such as 8K and 4K."""

    item = models.ForeignKey(Item, on_delete=models.CASCADE, related_name='files')
    path = models.FileField()
    width = models.PositiveIntegerField()
    height = models.PositiveIntegerField()
    bytes = models.PositiveBigIntegerField()
    duration = models.FloatField(default=0)
    fps = models.FloatField(default=0)
    codec = models.CharField(max_length=60, blank=True, default='')

    class Meta:
        ordering = [(models.F('width') * models.F('height')).desc(), '-bytes']

    @property
    def ratio(self):
        return round(self.width / self.height, 4)

    @property
    def timeline_share(self):
        """Longer films get a wider clip on the timeline, within reason."""
        return round(math.sqrt(max(1, self.duration)), 2)

    @property
    def clock(self):
        seconds = round(self.duration)
        hours, minutes, seconds = seconds // 3600, seconds // 60 % 60, seconds % 60
        return f'{hours}:{minutes:02d}:{seconds:02d}' if hours else f'{minutes}:{seconds:02d}'

    @property
    def resolution_name(self):
        """"8K", "4K" or plain pixel size, judged by the long side so vertical films count too."""
        long_side = max(self.width, self.height)
        return '8K' if long_side >= 7680 else '4K' if long_side >= 3840 else f'{self.width} × {self.height}'

    @property
    def for_player(self):
        return {
            'src': self.path.url,
            'width': self.width,
            'height': self.height,
            'fps': self.fps,
            'bitrate': int(self.bytes * 8 / self.duration) if self.duration else 0,
            'codec': self.codec,
            'label': self.resolution_name,
        }


class Upload(models.Model):
    """A film or photo that is still arriving, piece by piece."""

    id = models.CharField(primary_key=True, max_length=32)
    fingerprint = models.CharField(max_length=200)
    name = models.CharField(max_length=200)
    size = models.PositiveBigIntegerField()
    created_at = models.DateTimeField(auto_now_add=True)

    @property
    def part(self):
        return settings.DATA_DIR / f'{self.id}.part'


class Invite(models.Model):
    """A one-time link with which an admin chooses their own password."""

    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    token_hash = models.CharField(max_length=64, unique=True)
    expires_at = models.DateTimeField()


class LoginFailure(models.Model):
    address = models.CharField(max_length=60, db_index=True)
    at = models.DateTimeField(auto_now_add=True)
