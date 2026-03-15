const api = {
  schedule: "/schedule-booking",
  cancel: "/cancel-booking",
  list: "/list-bookings",
  chatbot: "/chatbot-response",
};

function renderResult(elementId, data, isError = false) {
  const el = document.getElementById(elementId);
  if (!el) return;
  if (isError) {
    el.textContent = "Error: " + (data?.detail || data?.message || String(data));
    el.classList.add("error");
  } else {
    el.textContent = JSON.stringify(data, null, 2);
    el.classList.remove("error");
  }
}

async function postJSON(path, body) {
  const res = await fetch(path, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });

  const json = await res.json().catch(() => ({}));
  if (!res.ok) {
    throw json;
  }
  return json;
}

function wireForm(formId, handler) {
  const form = document.getElementById(formId);
  if (!form) return;
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    const data = Object.fromEntries(new FormData(form).entries());

    // Convert empty strings to undefined so backend treats as missing
    Object.keys(data).forEach((k) => {
      if (data[k] === "") {
        data[k] = undefined;
      }
    });

    try {
      const result = await handler(data);
      renderResult(`${formId.replace("-form", "")}-result`, result);
    } catch (err) {
      renderResult(`${formId.replace("-form", "")}-result`, err, true);
    }
  });
}

wireForm("schedule-form", (data) =>
  postJSON(api.schedule, {
    first_name: data.first_name,
    last_name: data.last_name,
    email: data.email,
    check_in_date: data.check_in_date,
    check_out_date: data.check_out_date,
  })
);

wireForm("cancel-form", (data) =>
  postJSON(api.cancel, {
    first_name: data.first_name,
    booking_id: data.booking_id ? Number(data.booking_id) : null,
  })
);

wireForm("list-form", (data) =>
  postJSON(api.list, {
    first_name: data.first_name || null,
    booking_id: data.booking_id ? Number(data.booking_id) : null,
    booking_date: data.booking_date || null,
  })
);

wireForm("chat-form", (data) =>
  postJSON(api.chatbot, { question: data.question })
);
