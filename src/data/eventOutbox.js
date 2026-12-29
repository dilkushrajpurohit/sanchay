const DATABASE_NAME = 'sanchay-event-outbox';
const STORE_NAME = 'pending-events';

function openOutbox() {
  if (!('indexedDB' in window)) {
    return Promise.reject(new Error('Offline event storage is not available in this browser.'));
  }
  return new Promise((resolve, reject) => {
    const request = window.indexedDB.open(DATABASE_NAME, 1);
    request.onupgradeneeded = () => {
      if (!request.result.objectStoreNames.contains(STORE_NAME)) {
        request.result.createObjectStore(STORE_NAME, { keyPath: 'idempotency_key' });
      }
    };
    request.onsuccess = () => resolve(request.result);
    request.onerror = () => reject(request.error || new Error('Could not open offline event storage.'));
  });
}

export async function enqueueOfflineEvent(event) {
  const database = await openOutbox();
  return new Promise((resolve, reject) => {
    const transaction = database.transaction(STORE_NAME, 'readwrite');
    transaction.objectStore(STORE_NAME).put({
      ...event,
      queued_at: new Date().toISOString(),
    });
    transaction.oncomplete = () => {
      database.close();
      resolve();
    };
    transaction.onerror = () => {
      database.close();
      reject(transaction.error || new Error('Could not save event for offline replay.'));
    };
    transaction.onabort = () => {
      database.close();
      reject(transaction.error || new Error('Offline event save was interrupted.'));
    };
  });
}

export async function listOfflineEvents() {
  const database = await openOutbox();
  return new Promise((resolve, reject) => {
    const transaction = database.transaction(STORE_NAME, 'readonly');
    const request = transaction.objectStore(STORE_NAME).getAll();
    request.onsuccess = () => {
      database.close();
      resolve(request.result.sort((left, right) => left.queued_at.localeCompare(right.queued_at)));
    };
    request.onerror = () => {
      database.close();
      reject(request.error || new Error('Could not read queued offline events.'));
    };
  });
}

export async function removeOfflineEvent(idempotencyKey) {
  const database = await openOutbox();
  return new Promise((resolve, reject) => {
    const transaction = database.transaction(STORE_NAME, 'readwrite');
    transaction.objectStore(STORE_NAME).delete(idempotencyKey);
    transaction.oncomplete = () => {
      database.close();
      resolve();
    };
    transaction.onerror = () => {
      database.close();
      reject(transaction.error || new Error('Could not remove replayed offline event.'));
    };
    transaction.onabort = () => {
      database.close();
      reject(transaction.error || new Error('Offline event queue update was interrupted.'));
    };
  });
}
