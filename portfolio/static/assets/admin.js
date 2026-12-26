const csrf = document.querySelector('meta[name="csrf"]').content;
const $ = (selector, root = document) => root.querySelector(selector);

/** Builds an element: el('button', { type: 'button', onclick }, 'Save') */
function el(tag, props = {}, ...children) {
  const node = Object.assign(document.createElement(tag), props);
  node.append(...children);
  return node;
}

async function api(action, body = {}, params = {}) {
  const raw = body instanceof Blob;
  const response = await fetch(`api/${action}?${new URLSearchParams(params)}`, {
    method: 'POST',
    headers: { 'X-CSRFToken': csrf, 'Content-Type': raw ? 'application/octet-stream' : 'application/json' },
    body: raw ? body : JSON.stringify(body),
  });
  const answer = await response.json().catch(() => ({ error: `The server answered with an error (${response.status}).` }));
  if (!response.ok) throw Object.assign(new Error(answer.error), { status: response.status });
  return answer;
}

function submit(form, action, done) {
  form.addEventListener('submit', async (event) => {
    event.preventDefault();
    const button = $('.primary', form);
    button.disabled = true;
    try {
      await api(action, Object.fromEntries(new FormData(form)));
      done();
    } catch (error) {
      const place = $('.error', form);
      if (place) place.textContent = error.message;
      else toast(error.message);
    } finally {
      button.disabled = false;
    }
  });
}

let toastTimer;
function toast(text) {
  const box = $('#toast');
  box.textContent = text;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { box.textContent = ''; }, 6000);
}

const bytes = (n) => (n >= 1e9 ? `${(n / 1e9).toFixed(2)} GB` : n >= 1e6 ? `${(n / 1e6).toFixed(1)} MB` : `${Math.ceil(n / 1e3)} KB`);

// --- Reading films in this browser -----------------------------------------

/** Finds the index of an MP4 or MOV, so size and format are checked before the upload. */
async function readIndex(file) {
  let at = 0;
  while (at + 8 <= file.size) {
    const head = new DataView(await file.slice(at, at + 16).arrayBuffer());
    const type = String.fromCharCode(...new Uint8Array(head.buffer, 4, 4));
    let size = head.getUint32(0);
    let header = 8;
    if (size === 1) {
      size = Number(head.getBigUint64(8));
      header = 16;
    } else if (size === 0) {
      size = file.size - at;
    }
    if (type === 'moov') return file.slice(at + header, at + size);
    if (size < header) break;
    at += size;
  }
  throw new Error('This is not a complete MP4 or MOV film.');
}

const once = (target, good) => new Promise((resolve, reject) => {
  const timer = setTimeout(() => finish(reject, new Error('timeout')), 30000);
  const finish = (done, value) => {
    clearTimeout(timer);
    target.removeEventListener(good, onGood);
    target.removeEventListener('error', onBad);
    done(value);
  };
  const onGood = () => finish(resolve);
  const onBad = () => finish(reject, new Error('This browser cannot open the film.'));
  target.addEventListener(good, onGood);
  target.addEventListener('error', onBad);
});

/** Draws a source at the given width, never larger than it really is. */
async function still(source, sourceWidth, sourceHeight, maxWidth, quality) {
  const width = Math.min(maxWidth, sourceWidth);
  const canvas = el('canvas', { width, height: Math.round(width * sourceHeight / sourceWidth) });
  const context = canvas.getContext('2d');
  context.imageSmoothingQuality = 'high';
  context.drawImage(source, 0, 0, canvas.width, canvas.height);
  return toImage(canvas, quality);
}

async function toImage(canvas, quality) {
  const make = (type) => new Promise((resolve) => canvas.toBlob(resolve, type, quality));
  const webp = await make('image/webp');
  // Safari cannot write WebP and hands back a PNG.
  return webp?.type === 'image/webp' ? webp : make('image/jpeg');
}

const FRAMES = 12;

/** Makes the cover, the timeline strip and the scrub frames from the film on this computer. */
async function makeStills(file, item, report) {
  const video = el('video', { muted: true, playsInline: true, preload: 'auto' });
  const url = URL.createObjectURL(file);
  try {
    video.src = url;
    await once(video, 'loadeddata');
    const { videoWidth: width, videoHeight: height, duration } = video;
    const tileHeight = 208;
    const tileWidth = Math.round(tileHeight * width / height);
    const strip = el('canvas', { width: tileWidth * FRAMES, height: tileHeight });
    const context = strip.getContext('2d');
    context.imageSmoothingQuality = 'high';
    for (let index = 0; index < FRAMES; index++) {
      report(index / FRAMES);
      const seeked = once(video, 'seeked');
      video.currentTime = duration * (index + 0.5) / FRAMES;
      await seeked;
      context.drawImage(video, index * tileWidth, 0, tileWidth, tileHeight);
      await api('image', await still(video, width, height, 1920, 0.86), { item, role: 'frame', index });
      if (index === 4) await saveCover(video, width, height, item);
    }
    await api('image', await toImage(strip, 0.86), { item, role: 'strip' });
  } finally {
    video.removeAttribute('src');
    video.load();
    URL.revokeObjectURL(url);
  }
}

async function saveCover(source, width, height, item) {
  await api('image', await still(source, width, height, 3840, 0.92), { item, role: 'cover' });
  await api('image', await still(source, width, height, 1600, 0.9), { item, role: 'preview' });
}

async function saveCoverFromPhoto(file, item) {
  const bitmap = await createImageBitmap(file);
  await saveCover(bitmap, bitmap.width, bitmap.height, item);
  bitmap.close();
}

// --- Uploading -------------------------------------------------------------

let uploading = 0;
let line = Promise.resolve();
addEventListener('beforeunload', (event) => {
  if (uploading) event.preventDefault();
});

/** Adds a file to the queue. Files go up one after another. */
function enqueue(kind, file, item = null, project = null) {
  const list = project ? $(`#queue-${project}`) : $(`section[data-kind="${kind}"] .queue`);
  const status = el('p', {}, 'Waiting');
  const bar = el('progress', { max: 1, value: 0 });
  const cancel = el('button', { type: 'button' }, 'Cancel');
  const row = el('li', {}, el('strong', {}, file.name), cancel, bar, status);
  const job = { stop: false };
  cancel.onclick = () => {
    job.stop = true;
    row.remove();
  };
  list.append(row);
  uploading++;

  const run = async () => {
    row.className = '';
    try {
      if (job.stop) return;
      const notes = await upload(kind, file, item, project, job, bar, status);
      if (job.stop) return;
      bar.remove();
      cancel.textContent = 'Dismiss';
      status.textContent = [project ? 'Uploaded to this project.' : 'Uploaded. Check the details below and publish.', ...notes].join(' ');
      if (item) status.textContent = ['New version added.', ...notes].join(' ');
    } catch (error) {
      row.className = 'failed';
      status.textContent = error.message;
      // The server refused the file itself, so sending it again cannot help.
      if (error.status === 422) {
        cancel.textContent = 'Dismiss';
        return;
      }
      const again = el('button', { type: 'button' }, 'Try again');
      again.onclick = () => {
        again.replaceWith(cancel);
        uploading++;
        line = line.then(run);
      };
      cancel.replaceWith(again);
    } finally {
      uploading--;
      await refresh();
    }
  };
  line = line.then(run);
}

async function upload(kind, file, item, project, job, bar, status) {
  let notes = [];
  if (kind === 'film') {
    status.textContent = 'Checking size and format';
    ({ notes } = await api('inspect', await readIndex(file), { bytes: file.size }));
  }
  const fingerprint = [file.name, file.size, file.lastModified].join('|').slice(-200);
  let { id, offset, chunk } = await api('upload_start', { name: file.name, size: file.size, fingerprint });
  const begun = performance.now();
  const from = offset;
  let failures = 0;
  while (offset < file.size) {
    if (job.stop) return notes;
    try {
      ({ offset } = await api('upload_chunk', file.slice(offset, offset + chunk), { id, offset }));
      failures = 0;
    } catch (error) {
      if (error.status === 401 || error.status === 422 || ++failures > 8) throw error;
      status.textContent = 'Connection lost. Trying again';
      await new Promise((resolve) => { setTimeout(resolve, Math.min(30000, 1000 * 2 ** failures)); });
      continue;
    }
    const speed = (offset - from) / ((performance.now() - begun) / 1000);
    const left = Math.round((file.size - offset) / speed);
    bar.value = offset / file.size;
    status.textContent = `${bytes(offset)} of ${bytes(file.size)}, ${left > 90 ? `${Math.round(left / 60)} min` : `${left} s`} left`;
  }
  const done = await api('upload_finish', { id, kind, item, project });
  if (item) return notes;

  status.textContent = 'Making the cover';
  try {
    if (kind === 'film') {
      await makeStills(file, done.item, (part) => { bar.value = part; });
    } else {
      await saveCoverFromPhoto(file, done.item);
    }
  } catch {
    notes = ['The cover could not be made in this browser. Open Edit and add a cover image, or upload from Chrome or Safari.', ...notes];
  }
  return notes;
}

// --- Lists -----------------------------------------------------------------

const state = { projects: [], films: [], photos: [] };
// Films, photos and projects number their ids separately.
const openEditors = new Set();
const editorKey = (kind, item) => `${kind === 'project' ? 'project' : 'item'}-${item.id}`;

async function refresh() {
  const data = await api('overview');
  Object.assign(state, data);
  renderAdmins(data.admins);
  render('project', data.projects);
  render('film', data.films);
  render('photo', data.photos);
  $('#storage').textContent = `Storage used: ${bytes(data.used)}${data.plan_gb ? ` of ${data.plan_gb} GB` : ''}`;
}

const resolution = (file) => `${file.width} × ${file.height}`;

function render(kind, items) {
  const list = $(`section[data-kind="${kind}"] .items`);
  const existing = new Map([...list.children].map((row) => [row.item?.id, row]));
  list.replaceChildren(...items.map((item, index) => {
    const old = existing.get(item.id);
    // An open editor keeps what is being typed.
    const open = openEditors.has(editorKey(kind, item));
    const editor = old && open && old.item.files?.length === item.files?.length ? $('.editor', old) : null;
    const row = el('li', { item }, summary(kind, item, index, items));
    if (open) row.append(editor ?? (kind === 'project' ? makeProjectEditor(item) : makeEditor(kind, item)));
    // A new version rebuilds the tools beside the form, but not the form.
    const typed = open && old && !editor && $('.editor form', old);
    if (typed) $('.editor form', row).replaceWith(typed);
    if (open && kind === 'project') $('.contents', row).replaceChildren(...contents(item));
    return row;
  }));
  if (!items.length) list.append(el('li', {}, kind === 'project' ? 'No projects yet. Create the first one above.' : `No ${kind}s yet. Upload the first one above.`));
}

const act = (work, message) => async () => {
  try {
    await work();
    await refresh();
    if (message) toast(message);
  } catch (error) {
    toast(error.message);
  }
};

const inside = (project) => [...state.films, ...state.photos].filter((item) => item.project_id === project.id);
const count = (number, word) => number && `${number} ${word}${number === 1 ? '' : 's'}`;

function summary(kind, item, index, items) {
  const parts = kind === 'project' ? inside(item) : [];
  const cover = item.preview || item.cover || parts[0]?.preview || parts[0]?.cover;
  const picture = cover
    ? el('img', { src: cover, alt: '', loading: 'lazy' })
    : el('span', { className: 'no-cover' }, 'No cover');
  const details = kind === 'project'
    ? [count(parts.filter((part) => part.kind === 'film').length, 'film'), count(parts.filter((part) => part.kind === 'photo').length, 'photo'), !parts.length && 'Empty, so not on the site yet']
    : [...item.files.map(resolution), bytes(item.files.reduce((sum, file) => sum + file.bytes, 0)), state.projects.find((project) => project.id === item.project_id)?.title];
  const facts = [item.published ? 'Published' : 'Hidden', ...details];
  const move = (step, label, path) => {
    const button = el('button', { type: 'button', className: 'arrow', ariaLabel: `Move ${item.title} ${label}`, disabled: !items[index + step] });
    button.innerHTML = `<svg viewBox="0 0 24 24" aria-hidden="true"><path d="${path}"/></svg>`;
    button.onclick = act(() => {
      const ids = items.map((other) => other.id);
      [ids[index], ids[index + step]] = [ids[index + step], ids[index]];
      return api('order', { kind, ids });
    });
    return button;
  };
  const edit = el('button', { type: 'button', ariaExpanded: String(openEditors.has(editorKey(kind, item))) }, openEditors.has(editorKey(kind, item)) ? 'Close' : 'Edit');
  edit.onclick = () => {
    const key = editorKey(kind, item);
    if (!openEditors.delete(key)) openEditors.add(key);
    render(kind, state[`${kind}s`]);
  };
  const publish = el('button', { type: 'button', className: item.published ? '' : 'primary' }, item.published ? 'Hide' : 'Publish');
  publish.onclick = act(() => api(kind === 'project' ? 'project' : 'item', { id: item.id, published: !item.published }), item.published ? 'Hidden from the site' : 'Published');
  return el('div', { className: 'row' },
    picture,
    el('div', {}, el('strong', {}, item.title), el('p', {}, facts.filter(Boolean).join(', '))),
    el('div', { className: 'actions' }, move(-1, 'up', 'M12 19V5M6 11l6-6 6 6'), move(1, 'down', 'M12 5v14M6 13l6 6 6-6'), edit, publish));
}

const FIELDS = {
  film: [['title', 'Title'], ['category', 'Type, like Wedding film or Reel'], ['place', 'Place'], ['year', 'Date or year'], ['credit', 'Credits'], ['description', 'Description']],
  photo: [['title', 'Title'], ['credit', 'Credits']],
};

FIELDS.project = FIELDS.film;

/** The text fields of a film, photo or project. */
function detailsForm(kind, item) {
  const form = el('form', {});
  for (const [name, label] of FIELDS[kind]) {
    const id = `${name}-${editorKey(kind, item)}`;
    form.append(el('label', { htmlFor: id }, label), el(name === 'description' ? 'textarea' : 'input', { id, name, value: item[name] }));
  }
  if (kind === 'film') {
    const id = `cover-title-${item.id}`;
    const select = el('select', { id, name: 'cover_title' }, new Option('At the bottom', 'bottom'), new Option('In the middle', 'middle'), new Option('At the top', 'top'), new Option('No title, my cover already has one', 'none'));
    select.value = item.cover_title;
    form.append(el('label', { htmlFor: id }, 'Title on the home page cover'), select);
  }
  if (kind !== 'project' && state.projects.length) {
    const id = `project-of-${item.id}`;
    const select = el('select', { id, name: 'project_id' }, new Option('No project', ''), ...state.projects.map((project) => new Option(project.title, project.id)));
    select.value = item.project_id ?? '';
    form.append(el('label', { htmlFor: id }, 'Project'), select);
  }
  form.append(el('button', { className: 'primary' }, 'Save details'));
  form.onsubmit = (event) => {
    event.preventDefault();
    act(() => api(kind === 'project' ? 'project' : 'item', { id: item.id, ...Object.fromEntries(new FormData(form)) }), 'Details saved')();
  };
  return form;
}

function makeEditor(kind, item) {
  return el('div', { className: 'editor' }, detailsForm(kind, item), kind === 'film' ? filmTools(item) : photoTools(item));
}

/** A button that opens the file chooser. */
function choose(label, accept, onFile, multiple = false) {
  const input = el('input', { type: 'file', accept, multiple });
  input.onchange = () => {
    for (const file of input.files) onFile(file);
    input.value = '';
  };
  return el('label', { className: 'pick' }, label, input);
}

const FILM_FILES = '.mp4,.mov,.m4v,video/mp4,video/quicktime';
const PHOTO_FILES = 'image/jpeg,image/png,image/webp,image/avif';

function makeProjectEditor(project) {
  const remove = el('button', { type: 'button', className: 'danger' }, 'Delete this project');
  remove.onclick = () => ask(remove, 'Its films and photos stay on the site.', 'Delete', async () => {
    await api('project_delete', { id: project.id });
    openEditors.delete(editorKey('project', project));
  });
  const setCover = (file) => act(async () => {
    const bitmap = await createImageBitmap(file);
    await api('image', await still(bitmap, bitmap.width, bitmap.height, 3840, 0.92), { item: project.id, role: 'project' });
    bitmap.close();
  }, 'Cover changed')();
  return el('div', { className: 'editor' },
    detailsForm('project', project),
    el('div', {},
      el('h2', {}, 'Films and photos'),
      el('div', { className: 'media-tools' },
        choose('Upload films', FILM_FILES, (file) => enqueue('film', file, null, project.id), true),
        choose('Upload photos', PHOTO_FILES, (file) => enqueue('photo', file, null, project.id), true)),
      el('ul', { className: 'queue', id: `queue-${project.id}`, ariaLabel: 'Uploads' }),
      el('ul', { className: 'contents' }),
      el('small', {}, 'To add something already uploaded, open it under Films or Photos and pick this project.'),
      el('div', { className: 'media-tools' }, choose('Upload a cover image', 'image/*', setCover), remove)));
}

/** What a project holds, with a way to take each piece out. */
function contents(project) {
  return inside(project).map((item) => {
    const out = el('button', { type: 'button' }, 'Take out');
    out.onclick = act(() => api('item', { id: item.id, project_id: 0 }), `Taken out. It is still under ${item.kind === 'film' ? 'Films' : 'Photos'}.`);
    const picture = el('img', { src: item.preview || item.cover || '', alt: '', loading: 'lazy' });
    return el('li', {}, picture, el('span', {}, item.title), out);
  });
}

// --- Admins ----------------------------------------------------------------

function renderAdmins(admins) {
  $('#admins')?.replaceChildren(...admins.map((admin) => {
    const status = admin.is_owner ? 'Owner' : admin.joined ? 'Admin' : 'Invited, has not signed in yet';
    const row = el('li', {}, el('div', {}, el('strong', {}, admin.username), el('p', {}, status)));
    if (!admin.is_owner) {
      const link = el('button', { type: 'button' }, admin.joined ? 'New password link' : 'New invite link');
      link.onclick = act(async () => showInvite(admin.username, await api('admin_invite', { id: admin.id })));
      const remove = el('button', { type: 'button', className: 'danger' }, 'Remove');
      remove.onclick = () => ask(remove, `Remove ${admin.username}?`, 'Remove', () => api('admin_remove', { id: admin.id }));
      row.append(el('div', { className: 'actions' }, link, remove));
    }
    return row;
  }));
}

function showInvite(username, { invite }) {
  const url = `${location.origin}${location.pathname}#invite=${invite}`;
  const field = el('input', { readOnly: true, value: url, ariaLabel: `Link for ${username}` });
  field.onfocus = () => field.select();
  const copy = el('button', { type: 'button' }, 'Copy link');
  copy.onclick = async () => {
    try {
      await navigator.clipboard.writeText(url);
      toast('Link copied');
    } catch {
      field.focus();
    }
  };
  $('#invite-link').replaceChildren(el('p', {}, `Send this link to ${username} yourself. It works once, for 7 days, and lets them choose their own password.`), field, copy);
}

function photoTools(item) {
  return el('div', {}, el('img', { className: 'full', src: item.cover || item.files[0].path, alt: '' }), removal(item, 'photo'));
}

function filmTools(item) {
  const video = el('video', { controls: true, muted: true, playsInline: true, preload: 'metadata', src: item.files.at(-1).path, poster: item.preview });
  const take = el('button', { type: 'button' }, 'Use this frame as cover');
  take.onclick = act(async () => {
    if (!video.videoWidth || video.readyState < 2) throw new Error('Play or seek the film first, then pick the frame.');
    video.pause();
    await saveCover(video, video.videoWidth, video.videoHeight, item.id);
  }, 'Cover changed');
  const versions = item.files.map((file) => {
    const row = el('li', {}, `${resolution(file)}, ${file.codec.split('.')[0]}, ${bytes(file.bytes)}`);
    if (item.files.length > 1) {
      const remove = el('button', { type: 'button', className: 'danger' }, 'Remove');
      remove.onclick = () => ask(remove, 'Remove this version?', 'Remove', () => api('delete_file', { id: file.id }));
      row.append(remove);
    }
    return row;
  });
  return el('div', {},
    video,
    el('div', { className: 'media-tools' }, take, choose('Upload a cover image', 'image/*', (file) => act(() => saveCoverFromPhoto(file, item.id), 'Cover changed')())),
    el('h2', {}, 'Versions'),
    el('ul', { className: 'versions' }, ...versions),
    el('small', {}, 'Visitors get the sharpest version their device can play. For an 8K film, add a 4K version too.'),
    el('div', { className: 'media-tools' }, choose('Add another version', FILM_FILES, (file) => enqueue('film', file, item.id))),
    removal(item, 'film'));
}

function removal(item, kind) {
  const button = el('button', { type: 'button', className: 'danger' }, `Delete this ${kind}`);
  button.onclick = () => ask(button, 'This deletes the original file from the site for good.', 'Delete', async () => {
    await api('delete', { id: item.id });
    openEditors.delete(editorKey(kind, item));
  });
  return el('div', { className: 'media-tools' }, button);
}

/** Replaces a button with a question, in place. */
function ask(button, question, yes, work) {
  const keep = el('button', { type: 'button' }, 'Keep');
  const go = el('button', { type: 'button', className: 'primary' }, yes);
  const box = el('div', { className: 'confirm' }, el('span', {}, question), go, keep);
  keep.onclick = () => box.replaceWith(button);
  go.onclick = act(work);
  button.replaceWith(box);
  keep.focus();
}

// --- Start -----------------------------------------------------------------

function showSection() {
  const name = ['projects', 'films', 'photos', 'text', 'account'].find((id) => `#${id}` === location.hash) ?? 'projects';
  for (const section of document.querySelectorAll('main > section')) section.hidden = section.id !== name;
  for (const link of document.querySelectorAll('header nav a')) {
    if (link.hash === `#${name}`) link.setAttribute('aria-current', 'page');
    else link.removeAttribute('aria-current');
  }
  scrollTo(0, 0);
}

function startAdmin() {
  for (const drop of document.querySelectorAll('.drop')) {
    const kind = drop.closest('section').dataset.kind;
    const input = $('input', drop);
    input.onchange = () => {
      for (const file of input.files) enqueue(kind, file);
      input.value = '';
    };
    for (const name of ['dragover', 'dragleave', 'drop']) {
      drop.addEventListener(name, (event) => {
        event.preventDefault();
        drop.classList.toggle('over', name === 'dragover');
        if (name === 'drop') for (const file of event.dataTransfer.files) enqueue(kind, file);
      });
    }
  }
  $('#new-project').onsubmit = (event) => {
    event.preventDefault();
    const form = event.target;
    act(async () => {
      const { id } = await api('project_add', Object.fromEntries(new FormData(form)));
      openEditors.add(editorKey('project', { id }));
      form.reset();
    }, 'Project created. Add its films and photos, then publish.')();
  };
  const newAdmin = $('#new-admin');
  if (newAdmin) {
    newAdmin.onsubmit = (event) => {
      event.preventDefault();
      const { username } = Object.fromEntries(new FormData(newAdmin));
      act(async () => {
        showInvite(username, await api('admin_add', { username }));
        newAdmin.reset();
      })();
    };
  }
  submit($('#settings'), 'site_text', () => toast('Text saved'));
  submit($('#change-password'), 'password', () => {
    $('#change-password').reset();
    toast('Password changed');
  });
  $('#logout').onclick = async () => {
    await api('logout');
    location.reload();
  };
  addEventListener('hashchange', showSection);
  showSection();
  refresh().then(() => {
    for (const [key, value] of Object.entries(state.settings)) $('#settings').elements[key].value = value;
  }, (error) => toast(error.message));
}

const door = $('#login') ?? $('#setup');
if (door) {
  submit(door, door.id, () => location.reload());
  const [, invite] = location.hash.match(/^#invite=([a-f0-9]+)$/) ?? [];
  if (invite) {
    const form = $('#accept_invite');
    form.append(el('input', { type: 'hidden', name: 'invite', value: invite }));
    form.hidden = false;
    door.hidden = true;
    submit(form, form.id, () => location.replace(location.pathname));
  }
}
else startAdmin();
