(function () {
  const service = window.HrisOfflineAttendance;
  const account = service.restore();
  document.getElementById('offline-account').textContent = account ?
    'Trusted phone account: ' + account.name : 'No trusted staff account on this phone.';
  document.getElementById('offline-retry').addEventListener('click', service.sync);
  const punchMessage = document.getElementById('offline-punch-message');
  document.getElementById('offline-clock-form').addEventListener('submit', async event => {
    event.preventDefault();
    try {
      const data = { event_time: new Date().toISOString() };
      data[event.submitter.name] = '1';
      const punch = await service.submitPunch(data);
      punchMessage.textContent = service.punchMessage(punch);
    } catch (error) {
      punchMessage.textContent = 'Could not save on this phone: ' + error.message;
    }
  });
  window.addEventListener('hris-attendance-synced', event => {
    if (event.detail.kind !== 'attendance') return;
    const data = event.detail.data;
    if (!service.isToday(data.event_time)) {
      punchMessage.textContent = 'An earlier attendance entry synced. Today’s status is unchanged.';
      return;
    }
    const result = event.detail.result;
    const label = data.clockin ? 'Clock-in' : 'Clock-out';
    const time = data.clockin ? (result.clock_in || data.event_time) :
      (result.recorded_clock_out || data.event_time);
    punchMessage.textContent = label + ' successful and confirmed at ' + service.punchTime(time) +
      ' (Philippine time).';
  });
  window.addEventListener('hris-attendance-rejected', event => {
    const data = event.detail.data;
    if (!service.isToday(data.event_time)) return;
    const result = event.detail.result;
    const recorded = data.clockin ? result.clock_in : result.clock_out;
    punchMessage.textContent = recorded ? service.punchMessage({
      state: 'confirmed', action: data.clockin ? 'clockin' : 'clockout', time: recorded
    }) + ' The saved entry still needs Admin review.' :
      'Not confirmed. Saved on this phone. ' + (result.message || 'Contact Admin.');
  });
  document.getElementById('offline-correction-form').addEventListener('submit', event => {
    event.preventDefault();
    const form = event.currentTarget;
    const data = Object.fromEntries(new FormData(form));
    if (!data.reason.trim() || data.requested_clock_in.slice(0, 10) !== data.correction_date ||
        (data.requested_clock_out && (data.requested_clock_out.slice(0, 10) !== data.correction_date ||
          data.requested_clock_out <= data.requested_clock_in))) {
      document.getElementById('offline-attendance-status').textContent = 'Complete the reason and matching dates; clock-out must be later than clock-in.';
      return;
    }
    try {
      service.submit('correction', data);
      form.reset();
    } catch (error) {
      document.getElementById('offline-attendance-status').textContent = 'Could not save on this phone: ' + error.message;
    }
  });
})();
