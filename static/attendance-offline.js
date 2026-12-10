(function () {
  const prefix = 'hris.offline.event.';
  const accountKey = 'hris.offline.account';
  const confirmedPrefix = 'hris.offline.confirmed.';
  let account = null;
  let syncing = false;
  let syncRequested = false;

  function readEvents() {
    if (!account) return [];
    const accountPrefix = prefix + account.id + '.';
    return Object.keys(localStorage)
      .filter(key => key.startsWith(accountPrefix))
      .map(key => JSON.parse(localStorage.getItem(key)))
      .filter(Boolean)
      .sort((a, b) => a.created.localeCompare(b.created) || a.id.localeCompare(b.id));
  }

  function eventKey(event) {
    return prefix + event.employeeId + '.' + event.id;
  }

  function manilaDate(value) {
    const parts = new Intl.DateTimeFormat('en-CA', {
      timeZone: 'Asia/Manila', year: 'numeric', month: '2-digit', day: '2-digit'
    }).formatToParts(value);
    const part = name => parts.find(item => item.type === name).value;
    return part('year') + '-' + part('month') + '-' + part('day');
  }

  function asDate(value) {
    return new Date(/(?:Z|[+-]\d\d:\d\d)$/.test(value) ? value : value + '+08:00');
  }

  function punchTime(value) {
    return new Intl.DateTimeFormat('en-PH', {
      timeZone: 'Asia/Manila', hour: 'numeric', minute: '2-digit'
    }).format(asDate(value));
  }

  function isToday(value) {
    return manilaDate(asDate(value)) === manilaDate(new Date());
  }

  function punchMessage(punch) {
    const label = punch.action === 'clockin' ? 'Clock-in' : 'Clock-out';
    const time = punchTime(punch.time);
    if (punch.state === 'confirmed') {
      return 'Already clocked ' + (punch.action === 'clockin' ? 'in' : 'out') +
        ' at ' + time + ' (Philippine time). Confirmed by server.';
    }
    return label + ' saved on this phone at ' + time + ' (Philippine time). ' +
      (punch.error ? 'Needs attention: ' + punch.error : 'Waiting for server confirmation.');
  }

  function storeConfirmed(employeeId, date, clockin, clockout) {
    localStorage.setItem(confirmedPrefix + employeeId, JSON.stringify({
      date, clockin: clockin || '', clockout: clockout || ''
    }));
  }

  function rememberResult(event, result) {
    if (event.kind !== 'attendance') return;
    const date = manilaDate(asDate(event.data.event_time));
    const key = confirmedPrefix + event.employeeId;
    const existing = JSON.parse(localStorage.getItem(key) || 'null');
    const previous = existing && existing.date === date ? existing : {};
    const clockin = result.recorded_clock_in || result.clock_in ||
      (result.status === 'success' && event.data.clockin ? event.data.event_time : previous.clockin);
    const clockout = result.recorded_clock_out || result.clock_out ||
      (result.status === 'success' && event.data.clockout ? event.data.event_time : previous.clockout);
    if (date === manilaDate(new Date())) storeConfirmed(event.employeeId, date, clockin, clockout);
  }

  function status(message, error) {
    const element = document.getElementById('offline-attendance-status');
    if (element) {
      element.textContent = message;
      element.dataset.error = error ? 'true' : 'false';
    }
  }

  function showLegacyNotice() {
    const legacy = localStorage.getItem('hrisAttendanceQueue');
    const notice = document.getElementById('offline-attendance-legacy');
    if (notice) {
      const otherAccount = Object.keys(localStorage).some(key =>
        key.startsWith(prefix) && !key.startsWith(prefix + account.id + '.')
      );
      notice.textContent = legacy && legacy !== '[]' ?
        'An older unassigned offline queue exists. Contact Admin before removing it.' :
        otherAccount ? 'Another staff account has entries waiting on this phone. Sign in to that account to sync them.' : '';
    }
  }

  function render() {
    const list = document.getElementById('offline-attendance-queue');
    if (!list) return;
    list.replaceChildren();
    const events = readEvents();
    if (!events.length) {
      list.textContent = 'No attendance or correction waiting to sync.';
      return;
    }
    events.forEach(event => {
      const item = document.createElement('li');
      const label = event.kind === 'correction' ? 'Correction ' + event.data.correction_date :
        (event.data.clockin ? 'Clock-in' : 'Clock-out') + ' ' + event.data.event_time;
      item.append(document.createTextNode(label + ' — ' + (event.error || 'Waiting to sync') + ' '));
      const discard = document.createElement('button');
      discard.type = 'button';
      discard.textContent = 'Remove from queue';
      discard.addEventListener('click', () => {
        if (!confirm('Remove this event? It may not be recorded. Check with Admin before removing it.')) return;
        localStorage.removeItem(eventKey(event));
        render();
      });
      item.append(discard);
      list.append(item);
    });
  }

  async function sync() {
    if (!account || !navigator.onLine) return;
    if (syncing) {
      syncRequested = true;
      return;
    }
    syncing = true;
    try {
      const events = readEvents();
      const ordered = events.filter(event => event.kind === 'correction')
        .concat(events.filter(event => event.kind === 'attendance'));
      let completed = 0;
      let conflict = false;
      let stopped = false;
      const today = manilaDate(new Date());
      for (const event of ordered) {
        if (conflict && event.kind === 'attendance' &&
            manilaDate(new Date(event.data.event_time)) !== today) {
          continue;
        }
        const form = new FormData();
        Object.entries(event.data).forEach(([key, value]) => form.append(key, value));
        form.append('client_event_id', event.id);
        form.append('client_employee_id', String(event.employeeId));
        const url = event.kind === 'correction' ? '/attendance/correction' : '/attendance_api/' + event.employeeId;
        let response;
        let result;
        try {
          response = await fetch(url, {
            method: 'POST', body: form, credentials: 'same-origin',
            headers: { 'X-Requested-With': 'XMLHttpRequest' }
          });
          if (response.redirected || !response.headers.get('content-type')?.includes('application/json')) {
            throw new Error('Sign in to the same staff account to sync.');
          }
          result = await response.json();
        } catch (error) {
          event.error = 'Could not reach HRIS. Check your connection and sign in to the same staff account, then retry sync.';
          localStorage.setItem(eventKey(event), JSON.stringify(event));
          status(event.error, true);
          if (event.kind === 'attendance') {
            window.dispatchEvent(new CustomEvent('hris-attendance-rejected', {
              detail: { data: event.data, result: { message: event.error } }
            }));
          }
          stopped = true;
          break;
        }
        if (!response.ok || result.status !== 'success') {
          event.error = result.message || 'Could not sync. Contact Admin.';
          localStorage.setItem(eventKey(event), JSON.stringify(event));
          if (event.kind === 'attendance') {
            if (result.code === 'attendance_already_exists' || result.code === 'attendance_clockout_exists') {
              rememberResult(event, result);
            }
            window.dispatchEvent(new CustomEvent('hris-attendance-rejected', {
              detail: { data: event.data, result }
            }));
          }
          if (event.kind === 'attendance' && event.data.clockin &&
              result.code === 'attendance_already_exists') {
            conflict = true;
            continue;
          }
          status(event.error, true);
          stopped = true;
          break;
        }
        rememberResult(event, result);
        localStorage.removeItem(eventKey(event));
        completed += 1;
        window.dispatchEvent(new CustomEvent('hris-attendance-synced', {
          detail: { kind: event.kind, data: event.data, result }
        }));
      }
      render();
      if (completed && !readEvents().length) {
        status('Attendance and correction entries synced successfully.', false);
      } else if (conflict && !stopped) {
        status('Some entries need Admin review. Older entries remain on this phone; today’s punches can still sync.', true);
      }
    } catch (error) {
      status('Offline queue could not be read or updated. Contact Admin: ' + error.message, true);
    } finally {
      syncing = false;
      if (syncRequested) {
        syncRequested = false;
        sync();
      }
    }
  }

  function configure(id, name, todayState) {
    account = { id: String(id), name };
    try {
      localStorage.setItem(accountKey, JSON.stringify(account));
      if (todayState) {
        storeConfirmed(account.id, todayState.date, todayState.clockin, todayState.clockout);
      }
      render();
      showLegacyNotice();
    } catch (error) {
      account = null;
      status('Offline storage is unavailable or damaged. Contact Admin: ' + error.message, true);
      return;
    }
    const readiness = document.getElementById('offline-attendance-readiness');
    if ('serviceWorker' in navigator) {
      if (readiness) readiness.textContent = 'Preparing offline access on this phone...';
      navigator.serviceWorker.register('/service-worker.js').then(registration => {
        const worker = registration.installing;
        if (worker) worker.addEventListener('statechange', () => {
          if (worker.state === 'redundant' && readiness) {
            readiness.textContent = 'Offline access could not be prepared. Stay online and contact Admin.';
          }
        });
        return navigator.serviceWorker.ready;
      }).then(() => {
        if (readiness) readiness.textContent = 'Offline access is ready on this trusted phone.';
      }).catch(() => {
        if (readiness) readiness.textContent = 'Offline access could not be prepared. Stay online and contact Admin.';
      });
    } else if (readiness) {
      readiness.textContent = 'This browser cannot reopen attendance offline.';
    }
    sync();
  }

  function restore() {
    try {
      const value = localStorage.getItem(accountKey);
      if (!value) {
        status('Sign in online on this phone first to enable offline attendance.', true);
        return null;
      }
      account = JSON.parse(value);
      render();
      showLegacyNotice();
      sync();
      return account;
    } catch (error) {
      account = null;
      status('Offline storage is unavailable or damaged. Contact Admin: ' + error.message, true);
      return null;
    }
  }

  function submit(kind, data) {
    if (!account) throw new Error('Sign in online on this phone first.');
    const id = crypto.randomUUID();
    const event = { id, employeeId: account.id, kind, data, created: new Date().toISOString() };
    localStorage.setItem(eventKey(event), JSON.stringify(event));
    try {
      render();
    } catch (error) {
      status('Entry saved, but the queue cannot be displayed. Contact Admin: ' + error.message, true);
      return;
    }
    status('Saved on this phone and waiting for server confirmation.', false);
    sync();
  }

  async function submitPunch(data) {
    if (!account) throw new Error('Sign in online on this phone first.');
    const employeeId = account.id;
    const action = data.clockin ? 'clockin' : 'clockout';
    const date = manilaDate(asDate(data.event_time));
    const save = () => {
      if (!account || account.id !== employeeId) throw new Error('The staff account changed. Sign in again.');
      const confirmed = JSON.parse(localStorage.getItem(confirmedPrefix + employeeId) || 'null');
      if (confirmed && confirmed.date === date && confirmed[action]) {
        return { state: 'confirmed', action, time: confirmed[action] };
      }
      const pending = readEvents().find(event => event.kind === 'attendance' &&
        event.data[action] && manilaDate(asDate(event.data.event_time)) === date);
      if (pending) return { state: 'pending', action, time: pending.data.event_time, error: pending.error };
      const id = crypto.randomUUID();
      const event = { id, employeeId, kind: 'attendance', data, created: new Date().toISOString() };
      localStorage.setItem(eventKey(event), JSON.stringify(event));
      try {
        render();
        status('Saved on this phone and waiting for server confirmation.', false);
      } catch (error) {
        status('Entry saved, but the queue cannot be displayed. Contact Admin: ' + error.message, true);
      }
      setTimeout(sync, 0);
      return { state: 'pending', action, time: data.event_time };
    };
    if (navigator.locks && navigator.locks.request) {
      return navigator.locks.request('hris-attendance-' + employeeId + '-' + date, save);
    }
    return save();
  }

  window.addEventListener('online', sync);
  window.addEventListener('storage', event => {
    if (account && event.key && event.key.startsWith(prefix)) {
      showLegacyNotice();
      if (event.key.startsWith(prefix + account.id + '.')) sync();
    }
  });
  window.HrisOfflineAttendance = { configure, restore, submit, submitPunch, punchMessage, punchTime, isToday, sync };
})();
