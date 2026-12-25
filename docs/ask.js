/** Start a worker and return a function that gives it a task and waits for the answer. */
export function start(name, trouble) {
  const worker = new Worker(new URL(name, import.meta.url), { type: "module" });
  const waiting = new Map();
  let count = 0;
  worker.onmessage = ({ data: { id, result, error } }) => {
    const { resolve, reject } = waiting.get(id);
    waiting.delete(id);
    error ? reject(new Error(error)) : resolve(result);
  };
  worker.onerror = () => {
    for (const { reject } of waiting.values()) reject(new Error(trouble));
    waiting.clear();
  };
  return (task, value) =>
    new Promise((resolve, reject) => {
      waiting.set(++count, { resolve, reject });
      worker.postMessage({ id: count, task, value });
    });
}
