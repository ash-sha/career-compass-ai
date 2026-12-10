/* Account controls are enabled only when the server advertises authenticated mode. */
(() => {
  const find = (id) => document.getElementById(id);
  const form = find("account-form");
  const feedback = find("account-feedback");
  let mode = false;

  async function request(path, method = "GET", body) {
    const response = await fetch("/api/account" + path, method === "GET" ? {} : {
      method, headers: {"Content-Type": "application/json"}, body: JSON.stringify(body || {})
    });
    if (!response.ok) {
      const error = await response.json().catch(() => ({}));
      throw new Error(error.detail || "The account request failed.");
    }
    return response.json();
  }

  function render(account) {
    const entry = find("open-account");
    entry.hidden = false;
    entry.textContent = account.authenticated ? "Account" : "Sign in";
    form.hidden = account.authenticated;
    find("account-actions").hidden = !account.authenticated;
    find("account-role").textContent = account.admin ? "Administrator" : account.career_access
      ? "Career Watchlist member" : "Registered member";
    find("account-watchlist").hidden = !account.career_access;
    const watch = document.querySelector(".nav-list a[href='/watchlist']");
    if (watch) watch.hidden = !account.career_access;
  }

  request("").then((account) => {
    mode = true;
    render(account);
  }).catch(() => { /* The legacy loopback app has no account interface. */ });

  find("open-account").addEventListener("click", async () => {
    if (!mode) return;
    feedback.textContent = "";
    try { render(await request("")); } catch (error) { feedback.textContent = error.message; }
    find("account-dialog").showModal();
  });
  find("close-account").addEventListener("click", () => find("account-dialog").close());

  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    const submit = event.submitter;
    if (!submit) return;
    submit.disabled = true;
    feedback.textContent = "Contacting the sign-in provider…";
    try {
      const result = await request("/" + submit.value, "POST", Object.fromEntries(new FormData(form)));
      form.reset();
      if (result.signed_in) window.location.reload();
      else feedback.textContent = result.message;
    } catch (error) {
      feedback.textContent = error.message;
      form.elements.password.value = "";
    } finally {
      submit.disabled = false;
    }
  });

  find("account-signout").addEventListener("click", async () => {
    try { await request("/sign-out", "POST"); window.location.reload(); }
    catch (error) { feedback.textContent = error.message; }
  });

  find("account-delete").addEventListener("click", async () => {
    if (!window.confirm("Delete your Career Compass profile, watchlists, notifications and application history?")) return;
    try { await request("", "DELETE"); window.location.reload(); }
    catch (error) { feedback.textContent = error.message; }
  });
})();
