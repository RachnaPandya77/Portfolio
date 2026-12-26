# HarshPandya portfolio

A Django site with an admin page for uploading 4K to 8K films, photos and text.

- `portfolio/views.py`, `portfolio/templates/`: the public pages, at `/`, `/work` and so on, and the admin page at `/admin`
- `portfolio/api.py`: everything the admin page saves
- `portfolio/models.py`: projects, films, photos and site text
- `portfolio/static/assets/`: the design (CSS, JavaScript, fonts)
- `harshpandya/settings.py`: settings, such as the smallest accepted size
- `media/`: uploaded originals and the stills made from them (made on first start)
- `data/`: database, setup code and unfinished uploads (made on first start)

## Run it on a computer

Needs Python 3.10 or newer. In this folder, on Windows:

    py -m venv .venv
    .venv\Scripts\activate
    pip install -r requirements.txt
    python manage.py migrate
    python manage.py runserver

On Mac or Linux the first two lines are `python3 -m venv .venv` and `source .venv/bin/activate`.

Open http://localhost:8000/admin. The setup code it asks for is in `data/setup-code.txt`.

The first login is the owner. The owner adds other admins under Admins, and each gets a one-time link to choose a password. The same button makes a new link when an admin forgets theirs. If the owner forgets the password, run `python manage.py changepassword <username>`.

Run the tests with `python manage.py test`.

## Put it online

Django needs hosting that runs Python, such as a VPS. Shared PHP hosting, including Hostinger's Web and Cloud plans, cannot run it. These steps are for Ubuntu 24.04 with the domain already pointing at the server.

1. Install what it needs, and copy this folder to `/srv/harshpandya`:

        apt install python3-venv caddy
        cd /srv/harshpandya
        python3 -m venv .venv
        .venv/bin/pip install -r requirements.txt
        .venv/bin/python manage.py migrate
        chown -R www-data:www-data data media

2. Create `/etc/systemd/system/harshpandya.service`, with the real domain in `SITE_HOSTS`:

        [Unit]
        After=network.target

        [Service]
        User=www-data
        WorkingDirectory=/srv/harshpandya
        Environment=SITE_HOSTS=example.com,www.example.com
        ExecStart=/srv/harshpandya/.venv/bin/gunicorn harshpandya.wsgi --bind 127.0.0.1:8000 --workers 2 --threads 16 --timeout 300
        Restart=always

        [Install]
        WantedBy=multi-user.target

3. Put this in `/etc/caddy/Caddyfile`. Caddy gets the HTTPS certificate by itself:

        example.com, www.example.com {
            handle_path /media/* {
                root * /srv/harshpandya/media
                header Cache-Control "public, max-age=31536000, immutable"
                file_server
            }
            reverse_proxy 127.0.0.1:8000
        }

4. Start it with `systemctl enable --now harshpandya` and `systemctl reload caddy`, then open `/admin` on the domain.

With another web server, let it pass on uploads of at least 20 MB per request, and set the `X-Forwarded-For` and `X-Forwarded-Proto` headers.

**When updating a live site, never overwrite or delete `media/` or `data/`.** They hold all uploads and the login. Back up both. After copying new files, run `manage.py migrate` and restart the service.

## Quality

- Films and photos are stored byte for byte. Nothing is re-encoded.
- Files under 3840 pixels on the long side are refused. Change `MIN_LONG_SIDE` in `harshpandya/settings.py`.
- A film can hold several versions, such as 8K and 4K. The player picks the sharpest one the visitor's device plays smoothly.
- Best export for the web: H.264 MP4, 3840 × 2160, 35 to 45 Mbps. For 8K, use H.265 and add the 4K version.

The fonts are Bodoni Moda, EB Garamond and Tiro Devanagari Hindi, under the SIL Open Font License (`portfolio/static/assets/fonts/OFL.txt`).
