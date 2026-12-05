(function () {
  const service = window.HrisOfflineAttendance;
  const account = service.restore();
  document.getElementById('offline-account').textContent = account ?
    'Trusted phone account: ' + account.name : 'No trusted staff account on this phone.';
  document.getElementById('offline-retry').addEventListener('click', service.sync);
  document.getElementById('offline-clock-form').addEventListener('submit', event => {
    event.preventDefault();
    try {
      const data = { event_time: new Date().toISOString() };
      data[event.submitter.name] = '1';
      service.submit('attendance', data);
    } catch (error) {
      document.getElementById('offline-attendance-status').textContent = 'Could not save on this phone: ' + error.message;
    }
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
