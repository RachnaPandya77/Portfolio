import re

from django.http import Http404, HttpResponse, StreamingHttpResponse
from django.shortcuts import render
from django.utils.cache import patch_cache_control
from django.views.decorators.http import require_safe
from django.conf import settings

from .api import has_owner, setup_code
from .models import Item, Project, SiteText

# The five pages, in menu order: address name => label.
PAGES = {'home': 'Home', 'work': 'Work', 'about': 'About', 'service': 'Service', 'contact': 'Contact'}


def page(request, name, template=None, status=200, films=None, **context):
    """A public page. Every page carries the films, because any page can open the player."""
    films = Item.listing('film') if films is None else films
    return render(request, f'portfolio/{template or name}.html', {
        'site': SiteText.load(), 'pages': PAGES, 'page': name, 'films': films, 'film_data': [film.for_player for film in films], **context,
    }, status=status)


@require_safe
def home(request):
    return page(request, 'home')


def number(films):
    """The player looks films up by their place among all published films."""
    for index, film in enumerate(films):
        film.index = index
    return films


def published_projects(films, photos):
    return [project for project in Project.objects.filter(published=True) if project.show(films, photos)]


@require_safe
def work(request):
    films, photos = number(Item.listing('film')), Item.listing('photo')
    categories = list(dict.fromkeys(film.category for film in films if film.category))
    return page(request, 'work', films=films, photos=photos, projects=published_projects(films, photos), categories=categories)


@require_safe
def project(request):
    films, photos = number(Item.listing('film')), Item.listing('photo')
    projects = published_projects(films, photos)
    wanted = request.GET.get('name')
    place = next((place for place, project in enumerate(projects) if project.slug == wanted), None)
    if place is None:
        return page(request, 'work', 'project_missing', status=404, films=films)
    following = projects[(place + 1) % len(projects)]
    return page(request, 'work', 'project', films=films, project=projects[place], next=following if len(projects) > 1 else None)


@require_safe
def about(request):
    opening, *paragraphs = re.split(r'\n\s*\n', SiteText.load().about.strip())
    return page(request, 'about', opening=opening, paragraphs=paragraphs)


@require_safe
def service(request):
    films = Item.listing('film')
    services = []
    for index, block in enumerate(filter(None, re.split(r'\n\s*\n', SiteText.load().services.strip()))):
        title, _, text = block.strip().partition('\n')
        services.append({'title': title.strip(), 'text': text.strip(), 'still': films[index % len(films)] if films else None})
    return page(request, 'service', films=films, services=services)


@require_safe
def contact(request):
    return page(request, 'contact')


# --- Admin ------------------------------------------------------------------

# Name, label, hint and input type of each field under Site text.
TEXT_FIELDS = [
    ('name', 'Name', '', 'text'),
    ('role', 'Role', 'Shown in the browser tab and in search results', 'text'),
    ('city', 'City', '', 'text'),
    ('intro', 'Opening line on the home page', 'A new line moves the rest to the right', 'textarea'),
    ('invite', 'Line beside the big arrow', '', 'text'),
    ('about', 'About', 'The first paragraph is shown large, like a title card. Leave an empty line between paragraphs.', 'textarea'),
    ('services', 'Services', 'Service name on one line, its description on the next, then an empty line', 'textarea'),
    ('email', 'Email', '', 'email'),
    ('phone', 'Phone', 'With country code, like +91', 'tel'),
    ('whatsapp', 'WhatsApp number', 'With country code', 'tel'),
    ('instagram', 'Instagram', 'Username or full link', 'text'),
    ('youtube', 'YouTube', 'Channel handle or full link', 'text'),
    ('note', 'Small print', 'Shown at the bottom of the site', 'text'),
]


@require_safe
def admin(request):
    needs_setup = not has_owner()
    if needs_setup:
        setup_code()
    response = render(request, 'portfolio/admin.html', {
        'site': SiteText.load(), 'needs_setup': needs_setup, 'text_fields': TEXT_FIELDS, 'min_long_side': settings.MIN_LONG_SIDE,
    })
    patch_cache_control(response, no_store=True)
    response['X-Frame-Options'] = 'DENY'
    response['Content-Security-Policy'] = (
        "default-src 'self'; img-src 'self' blob: data:; media-src 'self' blob:; frame-ancestors 'none'; base-uri 'none'; form-action 'self'"
    )
    return response


# --- Films and photos -------------------------------------------------------

MEDIA_TYPES = {'mp4': 'video/mp4', 'jpg': 'image/jpeg', 'png': 'image/png', 'webp': 'image/webp', 'avif': 'image/avif'}


@require_safe
def media(request, name, extension):
    """
    Sends an upload, or the part of it that a player asks for when someone skips ahead.
    Hosting with its own web server can serve /media/ directly instead.
    """
    try:
        file = open(settings.MEDIA_ROOT / f'{name}.{extension}', 'rb')
    except FileNotFoundError:
        raise Http404
    size = file.seek(0, 2)
    start, end, status = 0, size - 1, 200
    asked = re.fullmatch(r'bytes=(\d*)-(\d*)', request.headers.get('Range', ''))
    if asked and any(asked.groups()):
        first, last = asked.groups()
        if first:
            start, end = int(first), min(end, int(last)) if last else end
        else:
            start = max(0, size - int(last))
        status = 206
        if start > end:
            file.close()
            return HttpResponse(status=416, headers={'Content-Range': f'bytes */{size}'})

    def pieces():
        with file:
            file.seek(start)
            left = end - start + 1
            while left > 0 and (piece := file.read(min(left, 256 * 1024))):
                left -= len(piece)
                yield piece

    if request.method == 'HEAD':
        file.close()
        response = HttpResponse(status=status)
    else:
        response = StreamingHttpResponse(pieces(), status=status)
        # Closes the file even if the visitor leaves before the first piece.
        response._resource_closers.append(file.close)
    response['Content-Type'] = MEDIA_TYPES[extension]
    response['Content-Length'] = end - start + 1
    response['Accept-Ranges'] = 'bytes'
    # A changed picture always gets a new name.
    response['Cache-Control'] = 'public, max-age=31536000, immutable'
    if status == 206:
        response['Content-Range'] = f'bytes {start}-{end}/{size}'
    return response
