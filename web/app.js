// Call Coach's page. Plain JavaScript, no libraries, nothing loaded from anywhere else.
'use strict';
const page = document.getElementById('page');
let timer = 0, here = 0;                       // here: which page is showing, so a slow answer can't draw over a newer page

function el(tag, props = {}, ...kids) {        // text only ever goes in as text, so nothing in a file or on a call can become part of the page
  const e = document.createElement(tag);
  for (const [k, v] of Object.entries(props)) {
    if (k.startsWith('on')) e.addEventListener(k.slice(2), v);
    else if (k === 'class') e.className = v;
    else if (k in e && k !== 'list') e[k] = v;
    else e.setAttribute(k, v);
  }
  e.append(...kids.flat(9).filter(k => k !== null && k !== undefined && k !== false && k !== ''));
  return e;
}
const p = (text, cls = '') => el('p', {class: cls}, text);

async function api(path, how = 'GET', body = undefined) {
  const raw = body instanceof Blob;
  let r;
  try {
    r = await fetch('/api/' + path, {method: how, headers: how === 'GET' ? {} : {'X-Coach': '1', ...(raw ? {} : {'Content-Type': 'application/json'})},
      body: body === undefined ? undefined : raw ? body : JSON.stringify(body)});
  } catch { throw new Error('Call Coach isn’t running. Open it from your Applications folder.'); }
  const d = await r.json().catch(() => ({error: 'Open Call Coach from its icon in the menu bar.'}));
  if (!r.ok) throw new Error(d.error || 'Something went wrong. Try again.');
  return d;
}
let toastTimer = 0;
function toast(text) { const t = document.getElementById('toast'); t.textContent = text; clearTimeout(toastTimer); toastTimer = setTimeout(() => { t.textContent = ''; }, 6000); }
const doing = fn => async ev => {              // a click that talks to the server: no double clicks, and errors are shown
  ev?.preventDefault?.();
  const b = ev?.submitter || ev?.currentTarget;
  if (b && 'disabled' in b) b.disabled = true;
  try { await fn(ev); } catch (e) { toast(e.message); } finally { if (b && 'disabled' in b) b.disabled = false; }
};
const go = to => { if (location.hash === to) show(); else location.hash = to; };

// ---- spaces ----
async function homePage() {
  const s = await api('state');
  if (!s.name || (!s.setup.ok && !s.spaces.length)) return go('#/setup');
  const name = el('input', {placeholder: 'Job interviews', maxLength: 60, 'aria-label': 'Name of the new space'});
  return [
    el('h1', {}, 'Spaces'),
    p('A space holds what the coach may know for one kind of call. During a call it reads that space and nothing else.', 'soft'),
    !s.setup.ok && el('p', {class: 'warn'}, 'Setup isn’t finished. ', el('a', {href: '#/setup'}, 'Finish it')),
    s.live && el('p', {}, 'A call is on. ', el('a', {href: '#/live'}, 'Go back to it')),
    s.spaces.length > 0 && el('ul', {class: 'list'}, s.spaces.map(x => el('li', {},
      el('div', {class: 'what'}, el('a', {href: '#/space/' + x.id}, x.name)),
      el('span', {class: 'soft small'}, x.files === 0 ? 'No files yet' : x.files === 1 ? '1 file' : x.files + ' files')))),
    el('form', {onsubmit: doing(async () => { const d = await api('spaces', 'POST', {name: name.value}); go('#/space/' + d.id); })},
      el('label', {}, 'New space'), name, el('div', {class: 'row'}, el('button', {class: 'main'}, 'Create'))),
  ];
}

async function spacePage(id) {
  const s = await api('spaces/' + id), drawn = here;
  const save = key => doing(async ev => { await api('spaces/' + id, 'POST', {[key]: ev.target.value}); });
  const files = el('ul', {class: 'list'}), planBox = el('div');
  const picker = el('input', {type: 'file', multiple: true, hidden: true, accept: '.pdf,.docx,.doc,.rtf,.odt,.txt,.md,.markdown,.csv,.html,.htm,.json,.vtt,.srt',
    onchange: () => add([...picker.files])});

  function drawFiles(list) {
    files.hidden = !list.length;
    files.replaceChildren(...list.map(f => el('li', {},
      el('div', {class: 'what'}, f.name, el('div', {class: 'soft small'}, f.words.toLocaleString() + ' words. ' +
        (f.share < 1 ? 'Only the first ' + Math.round(f.share * 100) + '% fits, so the coach won’t see the rest.' : 'The coach reads all of it.'))),
      el('button', {class: 'drop', onclick: doing(async () => { await api('spaces/' + id + '/files?name=' + encodeURIComponent(f.name), 'DELETE'); drawFiles((await api('spaces/' + id)).files); toast(f.name + ' is in the Trash.'); })}, 'Remove'))));
  }
  async function add(list) {
    for (const f of list) {
      try { await api('spaces/' + id + '/files?name=' + encodeURIComponent(f.name), 'POST', f); }
      catch (e) { toast(e.message); }
      if (here === drawn) drawFiles((await api('spaces/' + id)).files);
    }
    picker.value = '';
  }
  const drop = el('div', {id: 'drop', ondragover: ev => { ev.preventDefault(); drop.classList.add('over'); }, ondragleave: () => drop.classList.remove('over'),
    ondrop: ev => { ev.preventDefault(); drop.classList.remove('over'); add([...ev.dataTransfer.files]); }},
    'Drop a resume, notes or a job post here, or ', el('button', {type: 'button', onclick: () => picker.click()}, 'choose files'), picker);
  drawFiles(s.files);

  const who = el('input', {id: 'who', value: s.plan.who, placeholder: 'Dana Whitlock, engineering lead at Northwind', maxLength: 200});
  const topic = el('textarea', {id: 'topic', value: s.plan.topic, placeholder: 'First interview for the summer internship. Paste the invite or job post if you have it.', maxLength: 4000});
  const mins = el('input', {id: 'mins', type: 'number', min: 5, max: 240, value: s.plan.minutes});
  const keep = el('input', {type: 'checkbox'});
  const details = () => ({who: who.value, topic: topic.value, minutes: Number(mins.value)});
  const saveCall = doing(() => api('spaces/' + id + '/plan', 'POST', details()));
  for (const f of [who, topic, mins]) f.addEventListener('change', saveCall);
  const start = kind => doing(async () => {
    await api('spaces/' + id + '/plan', 'POST', details());
    await api('spaces/' + id + '/' + kind, 'POST', {keep: keep.checked}); go('#/live');
  });
  const write = doing(async () => { await api('spaces/' + id + '/plan', 'POST', {...details(), write: true}); poll(); });

  function drawPlan(d) {
    if (d.writing.busy) return planBox.replaceChildren(p('Writing your plan. This takes about half a minute.', 'soft'));
    const kids = [];
    if (d.writing.error) kids.push(p(d.writing.error, 'warn'));
    if (d.plan.text) {
      const x = d.parts;
      kids.push(el('div', {class: 'planview'},
        x.open && [el('h3', {}, 'Open with'), p(x.open)],
        x.answers.length > 0 && [el('h3', {}, 'If they ask'), el('dl', {}, x.answers.map(([q, a]) => [el('dt', {}, q), el('dd', {}, a)]))],
        x.questions.length > 0 && [el('h3', {}, 'Ask them'), el('ol', {}, x.questions.map(q => el('li', {}, q)))],
        x.close && [el('h3', {}, 'Close with'), p(x.close)]),
        el('div', {class: 'row'}, el('button', {onclick: () => editPlan(d)}, 'Edit the plan'), el('button', {onclick: write}, 'Write it again')));
    }
    planBox.replaceChildren(...kids);
  }
  function editPlan(d) {
    const box = el('textarea', {class: 'plan', value: d.plan.text, 'aria-label': 'The plan'});
    planBox.replaceChildren(p('Keep the four headings, so the coach can find each part.', 'soft small'), box, el('div', {class: 'row'},
      el('button', {class: 'main', onclick: doing(async () => { await api('spaces/' + id + '/plan/text', 'POST', {text: box.value}); drawPlan(await api('spaces/' + id)); })}, 'Save'),
      el('button', {onclick: () => drawPlan(d)}, 'Cancel')));
    box.focus();
  }
  async function poll() {
    const d = await api('spaces/' + id);
    if (here !== drawn) return;
    drawPlan(d);
    if (d.writing.busy) timer = setTimeout(() => poll().catch(e => toast(e.message)), 1000);
  }
  drawPlan(s);
  if (s.writing.busy) poll();

  const know = el('section', {}, el('h2', {}, 'What the coach may know'),
      el('label', {htmlFor: 'about'}, 'About you'),
      el('textarea', {id: 'about', value: s.about, placeholder: 'Who you are, what you’re working on, and what you want out of these calls.', maxLength: 20000, onchange: save('about')}),
      el('label', {}, 'Files'), drop, files,
      el('label', {htmlFor: 'never'}, 'Never bring up'),
      el('textarea', {id: 'never', value: s.never, placeholder: 'Things the coach has to keep off the call, like another offer.', maxLength: 5000, onchange: save('never')}));
  const next = el('section', {}, el('h2', {}, 'Your next call'),
      el('div', {class: 'two'}, el('div', {}, el('label', {htmlFor: 'who'}, 'Who you’re talking to'), who), el('div', {}, el('label', {htmlFor: 'mins'}, 'Minutes'), mins)),
      el('label', {htmlFor: 'topic'}, 'What it’s about'), topic,
      el('div', {class: 'row'}, el('button', {class: 'main', onclick: start('start')}, 'Start listening'), el('button', {onclick: write}, 'Write a plan first'),
        el('button', {onclick: start('practice')}, 'Practice call')),
      el('label', {class: 'check'}, keep, 'Keep a transcript of this call in this space'),
      p('Tell the other person you’re using a note taker, and ask if that’s okay. Some places, like California, require everyone to agree.', 'soft small'),
      planBox);
  return [
    el('h1', {}, s.name),
    p('These files stay on this Mac, in this space. When you write a plan or start a call, their text goes to Claude on your own account.', 'soft'),
    ...(s.about || s.files.length ? [next, know] : [know, next]),         // the first visit fills the space, later visits are about the call
    s.calls.length > 0 && el('section', {}, el('h2', {}, 'Kept calls'), el('ul', {class: 'list'}, s.calls.map(c => el('li', {},
      el('div', {class: 'what'}, el('a', {href: '#/space/' + id + '/call/' + c.id}, c.who || 'Call')), el('span', {class: 'soft small'}, c.when + ', ' + c.minutes + ' min'))))),
    el('section', {}, el('button', {class: 'drop', onclick: doing(async () => {
      if (!confirm('Move “' + s.name + '” and everything in it to the Trash?')) return;
      await api('spaces/' + id, 'DELETE'); go('#/'); })}, 'Delete this space')),
  ];
}

async function callPage(id, cid) {
  const c = await api('spaces/' + id + '/calls/' + cid);
  return [el('h1', {}, c.who || 'Call'), p(c.when + ', ' + c.minutes + ' minutes', 'soft'),
    ...c.blocks.map(([w, t]) => el('p', {}, el('b', {}, w + ': '), t)),
    el('div', {class: 'row'}, el('a', {href: '#/space/' + id}, 'Back'), el('button', {class: 'drop', onclick: doing(async () => { await api('spaces/' + id + '/calls/' + cid, 'DELETE'); go('#/space/' + id); })}, 'Move to the Trash'))];
}

// ---- setup ----
const command = text => [el('code', {}, text), el('button', {class: 'small', onclick: doing(async () => { await navigator.clipboard.writeText(text); toast('Copied.'); })}, 'Copy')];
async function setupPage() {
  const s = await api('state'), drawn = here, x = s.setup;
  const name = el('input', {id: 'name', value: s.name, placeholder: 'First name', maxLength: 40, autocomplete: 'given-name'});
  const key = el('input', {id: 'key', type: 'password', placeholder: 'Paste the key', autocomplete: 'off', spellcheck: false});
  const keyForm = el('form', {hidden: x.key, onsubmit: doing(async () => { await api('key', 'POST', {key: key.value}); key.value = ''; show(); })}, key, el('div', {class: 'row'}, el('button', {class: 'main'}, 'Save the key')));
  const done = text => el('p', {class: 'good'}, text);
  const again = () => el('button', {onclick: doing(() => show())}, 'Check again');
  if (x.sound.asking) timer = setTimeout(() => { if (here === drawn) show(); }, 1500);
  return [
    el('h1', {}, x.ok && s.name ? 'You’re set up' : 'Set up Call Coach'),
    x.ok && s.name ? el('p', {}, el('a', {href: '#/'}, 'Go to your spaces')) : p('Four things, about five minutes. You only do this once.', 'soft'),
    el('ol', {class: 'steps'},
      el('li', {}, el('h2', {}, 'Your name'), p('The coach uses it when it follows the call.', 'soft'),
        el('form', {onsubmit: doing(async () => { await api('name', 'POST', {name: name.value}); show(); })}, name, el('div', {class: 'row'}, el('button', {class: s.name ? '' : 'main'}, s.name ? 'Change' : 'Save')))),
      el('li', {}, el('h2', {}, 'Claude'),
        x.claude === 'ok' ? done('Signed in.') : [
          p('Claude does the thinking, on your own paid plan. Calls count toward that plan’s limits.', 'soft'),
          x.claude === 'missing' && [p('Open the Terminal app and paste this to install Claude Code:'), ...command('curl -fsSL https://claude.ai/install.sh | bash')],
          p(x.claude === 'missing' ? 'Then sign in with this:' : 'Open the Terminal app and paste this to sign in:'), ...command('~/.local/bin/claude auth login'),
          el('div', {class: 'row'}, again())]),
      el('li', {}, el('h2', {}, 'Deepgram'),
        x.key && done('Key saved in your Mac’s Keychain.'),
        !x.key && p('Deepgram turns speech into text while you talk.', 'soft'),
        !x.key && el('p', {}, 'Make an account at ', el('a', {href: 'https://console.deepgram.com/signup', target: '_blank', rel: 'noreferrer'}, 'console.deepgram.com'), ', create an API key, and paste it here.'),
        x.key && el('button', {onclick: ev => { keyForm.hidden = false; ev.currentTarget.hidden = true; key.focus(); }}, 'Replace the key'), keyForm),
      el('li', {}, el('h2', {}, 'Sound'),
        x.sound.mic && x.sound.system ? done('The coach can hear you and the other person.') : [
          p('macOS asks two questions: one for your microphone, one for the sound your Mac plays. Click Allow on both. You’ll hear a soft chime while it checks.', 'soft'),
          x.sound.asking ? p('Waiting for you to click Allow twice.') : el('div', {class: 'row'}, el('button', {class: 'main', onclick: doing(async () => { await api('sound', 'POST', {}); show(); })}, 'Ask me now')),
          !x.sound.asking && (x.sound.mic || x.sound.system) && p((x.sound.mic ? 'The microphone is allowed, but the Mac’s sound isn’t.' : 'The Mac’s sound is allowed, but the microphone isn’t.') +
            ' Turn Call Coach Live on in System Settings, Privacy & Security, then ask again.', 'warn')])),
  ];
}

// ---- the call ----
let size = Number(localStorage.getItem('size')) || 1;
async function livePage() {
  let v = await api('live');
  if (v.none) return go('#/');
  document.body.classList.add('call');
  page.style.setProperty('--size', size);
  const st = el('span', {class: 'st'}), clock = el('span'), big = el('div', {class: 'big'}), said = el('div', {class: 'said'}), qs = el('ul'), err = el('p', {class: 'warn'});
  const resize = by => { size = Math.min(1.5, Math.max(.7, Math.round((size + by) * 10) / 10)); localStorage.setItem('size', size); page.style.setProperty('--size', size); };
  const stop = el('button', {onclick: doing(async () => { if (v.over) go('#/space/' + v.space); else { await api('live/stop', 'POST', {}); await tick(); } })}, 'Stop listening');
  const drawn = here;
  const keep = (node, key, make) => { if (node.dataset.k !== key) { node.dataset.k = key; node.replaceChildren(...make().flat(9).filter(Boolean)); } };

  function main() {
    const a = v.answer, x = v.plan;
    if (a) return [
      a.they && el('p', {class: 'they'}, a.asked ? 'They asked ' : 'They said ', el('b', {}, a.they)),
      a.unknown && p('This isn’t in your notes, so answer it yourself. A safe line:', 'from warn'),
      el('p', {class: 'say' + (a.say.length > 130 ? ' long' : '')}, a.say),
      a.add.length > 0 && el('p', {class: 'add'}, 'You could add ', a.add.map(t => el('span', {}, t))),
      a.ask && el('p', {class: 'ask'}, el('small', {}, a.asked ? 'Ask' : 'Then ask'), a.ask),
      a.from && p('From ' + a.from, 'from'),
      a.also && p('They also said: ' + a.also, 'from'),
    ];
    if (v.practice) return [p('Practice call', 'they'), el('p', {class: 'say long'}, v.ready ? 'Your Mac will play the other person. Answer out loud, like a real call.' : 'Getting ready.')];
    return [p(x.open ? 'Open with' : 'Ask first', 'they'), el('p', {class: 'say long'}, x.open || 'Is it okay if I use a note taker?')];
  }
  function draw() {
    const a = v.answer, h = v.hearing;
    st.textContent = v.over ? 'Stopped' : !v.ready ? 'Getting ready' : v.quiet === null ? 'Listening, waiting for the call' : v.talking ? v.who + ' is talking' : a && a.draft ? 'Finishing the answer' : 'Your turn';
    st.className = 'st' + (v.over || !v.ready ? '' : v.talking ? ' talk' : v.quiet === null ? '' : ' you');
    clock.textContent = v.seconds ? Math.floor(v.seconds / 60) + ':' + String(v.seconds % 60).padStart(2, '0') + ' of ' + v.minutes + ':00' : '';
    stop.textContent = v.over ? 'Back to the space' : 'Stop listening';
    err.textContent = v.error || v.note || (!v.over && h.waited > 25 && !h.you ? 'The coach hasn’t heard you yet. Is the right microphone on?' : !v.over && h.waited > 45 && !h.them && !v.practice ? 'The coach hasn’t heard the other person yet.' : '');
    big.className = 'big' + (a && a.draft ? ' draft' : '') + (v.stale ? ' stale' : '');
    keep(big, JSON.stringify([a && {...a, draft: 0, seq: 0}, v.practice, a ? 0 : v.ready]), main);
    keep(qs, JSON.stringify([v.plan.questions, v.done]), () => v.plan.questions.map((q, i) => el('li', {class: v.done.includes(i + 1) ? 'y' : ''}, q)));
    keep(said, JSON.stringify(v.tail), () => v.tail.slice(-3).map(([w, t]) => el('p', {}, el('b', {}, w + ' '), t.length > 200 ? '… ' + t.slice(-200) : t)));
  }
  async function tick() {
    try { v = await api('live'); } catch (e) { st.textContent = e.message; }
    if (here !== drawn) return;
    if (v.none) return go('#/');
    draw();
  }
  const loop = async () => { await tick(); if (here === drawn) timer = setTimeout(loop, v.over ? 2000 : 250); };
  draw(); timer = setTimeout(loop, 250);
  return [el('div', {class: 'top'}, st, clock, el('span', {class: 'gap'}), el('button', {onclick: () => resize(-.1), 'aria-label': 'Smaller text'}, 'Smaller'), el('button', {onclick: () => resize(.1), 'aria-label': 'Bigger text'}, 'Bigger'), stop),
    err, big, el('div', {class: 'foot'}, said, qs)];
}

// ---- which page ----
async function show() {
  clearTimeout(timer);
  const mine = ++here, [, what = '', id = '', sub = '', cid = ''] = location.hash.split('/');
  if (what !== 'live') document.body.classList.remove('call');
  for (const a of document.querySelectorAll('nav a')) a.classList.toggle('on', a.getAttribute('href') === (what === 'setup' ? '#/setup' : '#/'));
  try {
    const kids = await (what === 'setup' ? setupPage() : what === 'live' ? livePage() : what === 'space' ? (sub === 'call' ? callPage(id, cid) : spacePage(id)) : homePage());
    if (kids && here === mine) page.replaceChildren(...kids.flat(9).filter(Boolean));
  } catch (e) { if (here === mine) page.replaceChildren(p(e.message, 'warn'), el('a', {href: '#/'}, 'Back to spaces')); }
}
let last = '';
addEventListener('hashchange', () => { if (location.hash !== last) scrollTo(0, 0); last = location.hash; show(); });
show();
