const films = JSON.parse(document.getElementById('film-data').textContent);
const calm = matchMedia('(prefers-reduced-motion: reduce)').matches || navigator.connection?.saveData;
const $ = (selector, root = document) => root.querySelector(selector);

/** Versions this device can play, sharpest smooth one first. */
async function playableVersions(film) {
  const checked = await Promise.all(film.files.map(async (file) => {
    const type = `video/mp4; codecs="${file.codec}"`;
    let smooth = true;
    let supported = document.createElement('video').canPlayType(type) !== '';
    if (navigator.mediaCapabilities && file.fps && file.bitrate) {
      try {
        const video = { contentType: type, width: file.width, height: file.height, bitrate: file.bitrate, framerate: file.fps };
        ({ supported, smooth } = await navigator.mediaCapabilities.decodingInfo({ type: 'file', video }));
      } catch { /* The browser does not know this codec string; canPlayType decides. */ }
    }
    return { file, supported, smooth };
  }));
  const usable = checked.filter((entry) => entry.supported);
  // If the browser is unsure about all of them, let it try.
  const list = usable.length ? usable : checked;
  return [...list.filter((entry) => entry.smooth), ...list.filter((entry) => !entry.smooth)].map((entry) => entry.file);
}

/** Shows the still at a position from 0 to 1, once it has loaded. */
function showFrame(img, film, position) {
  const index = Math.min(film.frames.length - 1, Math.floor(position * film.frames.length));
  const src = film.frames[index];
  if (!src || img.dataset.wanted === src) return;
  img.dataset.wanted = src;
  const loader = new Image();
  loader.src = src;
  loader.decode().then(() => {
    if (img.dataset.wanted !== src) return;
    img.src = src;
    img.hidden = false;
  }, () => {});
}

// --- Opening film and timeline ---------------------------------------------

function startHero() {
  const video = $('#hero-video');
  const still = $('#hero-frame');
  const timeline = $('#timeline');
  const clips = [...timeline.querySelectorAll('.clip')];
  const playhead = $('.playhead', timeline);
  const pause = $('#pause');
  const title = $('#now-title');
  let current = 0;
  let scrubbing = false;
  let stopped = calm;

  const place = (index, position) => {
    const clip = clips[index];
    playhead.style.transform = `translateX(${clip.offsetLeft + position * (clip.offsetWidth - 3)}px)`;
  };

  const load = async (index, position = 0) => {
    current = index;
    const film = films[index];
    title.textContent = film.title;
    video.poster = film.cover;
    const versions = await playableVersions(film);
    if (current !== index) return;
    // The opening uses the lightest version, which is still at least 4K.
    const file = versions.reduce((light, next) => (next.bitrate < light.bitrate ? next : light));
    video.preload = stopped ? 'none' : 'auto';
    video.src = file.src;
    video.currentTime = position * film.duration;
    place(index, position);
    if (!stopped) video.play().catch(() => {});
  };

  const setStopped = (value) => {
    stopped = value;
    if (stopped) video.pause();
    else video.play().catch(() => {});
    pause.classList.toggle('is-paused', stopped);
    pause.setAttribute('aria-label', stopped ? 'Play the opening film' : 'Pause the opening film');
  };

  pause.hidden = false;
  pause.addEventListener('click', () => setStopped(!stopped));
  setStopped(stopped);
  load(0);

  video.addEventListener('ended', () => load((current + 1) % films.length));
  video.addEventListener('error', () => {
    // Without a playable file the stills carry the opening.
    if (films[current].frames.length) showFrame(still, films[current], 0.4);
  });
  const follow = () => {
    if (!scrubbing) place(current, Math.min(1, video.currentTime / (films[current].duration || 1)) || 0);
    requestAnimationFrame(follow);
  };
  follow();

  const at = (event) => {
    const clip = event.target.closest('.clip');
    if (!clip) return null;
    const box = clip.getBoundingClientRect();
    const position = Math.min(0.999, Math.max(0, (event.clientX - box.left) / box.width));
    return { index: Number(clip.dataset.index), position };
  };
  timeline.addEventListener('pointermove', (event) => {
    const spot = event.pointerType === 'mouse' && at(event);
    if (!spot) return;
    scrubbing = true;
    place(spot.index, spot.position);
    title.textContent = films[spot.index].title;
    showFrame(still, films[spot.index], spot.position);
  });
  const release = () => {
    scrubbing = false;
    still.hidden = true;
    still.dataset.wanted = '';
    title.textContent = films[current].title;
  };
  timeline.addEventListener('pointerleave', release);
  timeline.addEventListener('click', (event) => {
    // Keyboard presses have no pointer position and start the film from the top.
    const spot = event.detail ? at(event) : { index: Number(event.target.closest('.clip')?.dataset.index), position: 0 };
    if (!spot || Number.isNaN(spot.index)) return;
    release();
    if (stopped) setStopped(false);
    load(spot.index, spot.position);
  });
  $('#watch').addEventListener('click', () => openFilm(current, video.currentTime));

  // Do not stream while the opening is out of sight.
  new IntersectionObserver(([entry]) => {
    if (!entry.isIntersecting) video.pause();
    else if (!stopped && !$('#player').open) video.play().catch(() => {});
  }).observe(video);

  drawStrips(clips);
}

/** Fills each clip with stills, as many as fit, cropped and never stretched. */
function drawStrips(clips) {
  const strips = films.map((film) => {
    const image = new Image();
    image.src = film.strip;
    return image;
  });
  const draw = (index) => {
    const image = strips[index];
    const canvas = $('canvas', clips[index]);
    if (!image.naturalWidth || !canvas.clientWidth) return;
    const ratio = Math.min(2, devicePixelRatio);
    const width = canvas.width = Math.round(canvas.clientWidth * ratio);
    const height = canvas.height = Math.round(canvas.clientHeight * ratio);
    const context = canvas.getContext('2d');
    const total = Math.max(1, films[index].frames.length);
    const tileWidth = image.naturalWidth / total;
    const count = Math.max(1, Math.min(total, Math.round(width / (height * tileWidth / image.naturalHeight))));
    const target = width / count;
    const scale = Math.max(target / tileWidth, height / image.naturalHeight);
    const sourceWidth = target / scale;
    const sourceHeight = height / scale;
    for (let i = 0; i < count; i++) {
      const tile = Math.floor(((i + 0.5) / count) * total);
      context.drawImage(image, tile * tileWidth + (tileWidth - sourceWidth) / 2, (image.naturalHeight - sourceHeight) / 2, sourceWidth, sourceHeight, i * target, 0, target, height);
    }
  };
  strips.forEach((image, index) => image.decode().then(() => draw(index), () => {}));
  new ResizeObserver(() => clips.forEach((_, index) => draw(index))).observe($('.track'));
}

// --- Film grid -------------------------------------------------------------

function startGrid() {
  for (const card of document.querySelectorAll('.film')) {
    const film = films[card.dataset.index];
    const picture = $('.picture', card);
    const playhead = $('.playhead', picture);
    const still = new Image();
    still.alt = '';
    still.hidden = true;
    playhead.before(still);
    picture.addEventListener('pointermove', (event) => {
      if (event.pointerType !== 'mouse' || !film.frames.length) return;
      const box = picture.getBoundingClientRect();
      const position = Math.min(0.999, Math.max(0, (event.clientX - box.left) / box.width));
      picture.classList.add('scrubbing');
      playhead.style.transform = `translateX(${position * (box.width - 3)}px)`;
      showFrame(still, film, position);
    });
    picture.addEventListener('pointerleave', () => {
      picture.classList.remove('scrubbing');
      still.hidden = true;
      still.dataset.wanted = '';
    });
    card.addEventListener('click', (event) => {
      if (event.ctrlKey || event.metaKey || event.shiftKey) return;
      event.preventDefault();
      openFilm(Number(card.dataset.index));
    });
  }

  const filters = $('.filters');
  filters?.addEventListener('click', (event) => {
    const button = event.target.closest('button');
    if (!button) return;
    for (const other of filters.children) other.setAttribute('aria-pressed', String(other === button));
    for (const card of document.querySelectorAll('.film')) {
      card.hidden = button.dataset.category !== '' && card.dataset.category !== button.dataset.category;
    }
  });
}

// --- Screening room --------------------------------------------------------

const player = $('#player');
const screen = $('video', player);
const message = $('.message', player);
let versions = [];
let active = null;

async function openFilm(index, from = 0) {
  const film = films[index];
  $('#hero-video')?.pause();
  $('#player-title').textContent = film.title;
  $('.meta', player).textContent = film.meta;
  $('.description', player).textContent = film.description;
  $('.credit', player).textContent = film.credit;
  message.textContent = '';
  screen.poster = film.cover;
  if (!player.open) player.showModal();
  history.replaceState(null, '', `#film-${film.slug}`);
  versions = await playableVersions(film);
  const quality = $('.quality', player);
  quality.replaceChildren(...film.files.map((file) => {
    const button = document.createElement('button');
    button.type = 'button';
    button.textContent = file.label;
    button.file = file;
    button.addEventListener('click', () => play(file, screen.currentTime));
    return button;
  }));
  play(versions[0], from);
}

function play(file, from) {
  active = file;
  message.textContent = '';
  for (const button of $('.quality', player).children) button.setAttribute('aria-pressed', String(button.file === file));
  screen.src = file.src;
  screen.currentTime = from;
  screen.play().catch(() => {});
}

screen.addEventListener('error', () => {
  if (!screen.getAttribute('src')) return;
  const next = versions[versions.indexOf(active) + 1];
  if (next) play(next, screen.currentTime);
  else message.textContent = 'This browser cannot play this film. Try the latest Chrome, Edge or Safari.';
});

player.addEventListener('close', () => {
  screen.pause();
  screen.removeAttribute('src');
  screen.load();
  history.replaceState(null, '', location.pathname + location.search);
  const hero = $('#hero-video');
  if (hero && !$('#pause').classList.contains('is-paused') && hero.offsetParent && scrollY < innerHeight) hero.play().catch(() => {});
});

for (const dialog of document.querySelectorAll('dialog')) {
  $('.close', dialog).addEventListener('click', () => dialog.close());
}

function openFromAddress() {
  const index = films.findIndex((film) => `#film-${film.slug}` === location.hash);
  if (index >= 0) openFilm(index);
}
addEventListener('hashchange', openFromAddress);

// --- Photos ----------------------------------------------------------------

function startPhotos() {
  const photos = [...document.querySelectorAll('.photo')];
  const lightbox = $('#lightbox');
  const image = $('img', lightbox);
  let current = 0;
  const show = (index) => {
    current = (index + photos.length) % photos.length;
    const photo = photos[current];
    // The grid copy appears at once and the untouched original replaces it.
    image.src = $('img', photo).currentSrc;
    image.alt = photo.dataset.title;
    $('p', lightbox).textContent = [photo.dataset.title, photo.dataset.credit].filter(Boolean).join(', ');
    const original = new Image();
    original.src = photo.href;
    original.decode().then(() => {
      if (photos[current] === photo) image.src = original.src;
    }, () => {});
  };
  photos.forEach((photo, index) => photo.addEventListener('click', (event) => {
    if (event.ctrlKey || event.metaKey || event.shiftKey) return;
    event.preventDefault();
    show(index);
    lightbox.showModal();
  }));
  $('.previous', lightbox).addEventListener('click', () => show(current - 1));
  $('.next', lightbox).addEventListener('click', () => show(current + 1));
  lightbox.addEventListener('keydown', (event) => {
    if (event.key === 'ArrowLeft') show(current - 1);
    if (event.key === 'ArrowRight') show(current + 1);
  });
}

// --- Menu, contact links and pointer -----------------------------------------

function startMenu() {
  const button = $('.menu-button');
  const menu = $('#menu');
  const set = (open) => {
    menu.classList.toggle('open', open);
    button.setAttribute('aria-expanded', String(open));
  };
  button.addEventListener('click', () => set(!menu.classList.contains('open')));
  menu.addEventListener('click', () => set(false));
  document.addEventListener('keydown', (event) => {
    if (event.key === 'Escape') set(false);
  });
}

const onComputer = matchMedia('(hover: hover) and (pointer: fine)').matches;

/** On a computer email opens as a new Gmail message; phones open their mail app. */
function mailLink(address, subject = '', body = '') {
  const encode = encodeURIComponent;
  return onComputer
    ? `https://mail.google.com/mail/?view=cm&fs=1&to=${encode(address)}&su=${encode(subject)}&body=${encode(body)}`
    : `mailto:${address}?subject=${encode(subject)}&body=${encode(body)}`;
}

function startContact() {
  if (onComputer) {
    for (const link of document.querySelectorAll('[data-email]')) {
      Object.assign(link, { href: mailLink(link.dataset.email), target: '_blank', rel: 'noopener' });
    }
  }
  const form = $('#enquiry');
  form?.addEventListener('submit', (event) => {
    event.preventDefault();
    const { name, project, date, message } = Object.fromEntries(new FormData(form));
    const day = date && new Date(`${date}T00:00`).toLocaleDateString('en-IN', { day: 'numeric', month: 'long', year: 'numeric' });
    const facts = [`Hi, this is ${name}.`];
    if (project) facts.push(`Project: ${project}`);
    if (day) facts.push(`Date: ${day}`);
    const text = `${facts.join('\n')}\n\n${message}`;
    const url = event.submitter?.value === 'email'
      ? mailLink(form.dataset.email, `${project || 'Enquiry'} from ${name}`, text)
      : `${form.dataset.whatsapp}?text=${encodeURIComponent(text)}`;
    const link = Object.assign(document.createElement('a'), { href: url, target: '_blank', rel: 'noopener' });
    link.click();
  });
}

/** Lets the invitation unspool when it scrolls into view. */
function startInvite() {
  const invite = $('.invite');
  if (!invite || calm) return;
  invite.classList.add('waiting');
  new IntersectionObserver(([entry], observer) => {
    if (!entry.isIntersecting) return;
    invite.classList.remove('waiting');
    observer.disconnect();
  }, { threshold: 0.4 }).observe(invite);
}

/** A film reel follows the mouse and rolls with it. */
function startPointer() {
  if (!onComputer) return;
  const reel = $('#reel-cursor');
  let turn = 0;
  let lastX = null;
  document.addEventListener('pointermove', (event) => {
    if (event.pointerType !== 'mouse') return;
    const { target, clientX, clientY } = event;
    // An open dialog covers the page, so the reel has to live inside it.
    const home = target.closest?.('dialog') ?? document.body;
    if (reel.parentElement !== home) home.append(reel);
    document.documentElement.classList.add('reel-pointer');
    if (!calm && lastX !== null) turn += (clientX - lastX) * 1.6;
    lastX = clientX;
    // Over words that can be clicked the reel shrinks and steps aside, so they stay readable.
    const words = target.closest?.('a, button, label') && !target.closest('.film, .photo, .project, .clip, .invite');
    const place = words ? `translate(${clientX + 13}px, ${clientY + 15}px) scale(0.62)` : `translate(${clientX}px, ${clientY}px)`;
    reel.style.transform = `${place} rotate(${turn}deg)`;
    reel.classList.toggle('over-link', Boolean(target.closest?.('a, button, label')));
    reel.toggleAttribute('hidden', Boolean(target.closest?.('input, textarea, dialog video')));
  }, { passive: true });
  document.documentElement.addEventListener('pointerleave', () => reel.toggleAttribute('hidden', true));
}

if ($('#hero-video')) startHero();
startGrid();
startPhotos();
startMenu();
startContact();
startInvite();
startPointer();
openFromAddress();
