// PPE home block. Runs inside a Custom HTML Block: `root_element` is its shadow root.

const $ = (sel) => root_element.querySelector(sel);
const esc = (v) => frappe.utils.escape_html(v == null ? "" : String(v));
const GOOD_WHEN_ZERO = ["approvals", "acknowledgement", "replace", "inspections", "exits", "charges"];

function go(route) {
	if (!route) return;
	if (route.form) {
		frappe.set_route("Form", route.form, route.name || route.form);
	} else if (route.report) {
		frappe.route_options = route.filters || null;
		frappe.set_route("query-report", route.report);
	} else if (route.list) {
		frappe.route_options = route.filters || null;
		frappe.set_route("List", route.list);
	}
}

function on_activate(el, fn) {
	el.addEventListener("click", fn);
	el.addEventListener("keydown", (e) => {
		if (e.key === "Enter" || e.key === " ") {
			e.preventDefault();
			fn();
		}
	});
}

const REDUCED_MOTION = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;

function time_of_day() {
	const h = new Date().getHours();
	return h < 12 ? "morning" : h < 17 ? "afternoon" : "evening";
}

function greeting(name) {
	const part = { morning: __("Good morning"), afternoon: __("Good afternoon"), evening: __("Good evening") }[time_of_day()];
	return name ? `${part}, ${esc(name)}` : part;
}

// The sunrise (or moonrise) plays in full on the first visit of the day
function set_sky() {
	const hero = $(".hero");
	hero.classList.remove("time-morning", "time-afternoon", "time-evening");
	hero.classList.add(`time-${time_of_day()}`);
	const key = `ppe_home_intro_${frappe.session.user}`;
	let seen = null;
	try {
		seen = localStorage.getItem(key);
	} catch (e) {
		seen = null;
	}
	const today = frappe.datetime.get_today();
	if (seen !== today && !REDUCED_MOTION) {
		hero.classList.add("intro");
		try {
			localStorage.setItem(key, today);
		} catch (e) {
			// private window: the intro just plays again next time
		}
	}
}

// ── slideshow ────────────────────────────────────────────────────────────────
const SLIDE_MS = 8000;
let slide_index = 0;
let slide_timer = null;
let paused = false;

function slides() {
	return [...root_element.querySelectorAll(".slide")].filter((s) => !s.classList.contains("hidden"));
}

function show_slide(i) {
	const all = slides();
	if (!all.length) return;
	slide_index = (i + all.length) % all.length;
	all.forEach((s, n) => s.classList.toggle("is-active", n === slide_index));
	root_element.querySelectorAll(".dot").forEach((d, n) => {
		d.classList.toggle("is-active", n === slide_index);
		d.setAttribute("aria-selected", n === slide_index ? "true" : "false");
	});
}

function render_dots() {
	const box = $(".dots");
	box.innerHTML = "";
	const all = slides();
	box.classList.toggle("hidden", all.length < 2);
	all.forEach((s, n) => {
		const d = document.createElement("button");
		d.className = `dot${n === slide_index ? " is-active" : ""}`;
		d.setAttribute("role", "tab");
		d.setAttribute("aria-label", s.querySelector(".eyebrow")?.textContent || __("Slide {0}", [n + 1]));
		d.addEventListener("click", () => {
			show_slide(n);
			start_slideshow();
		});
		box.appendChild(d);
	});
}

function start_slideshow(delay) {
	clearInterval(slide_timer);
	if (REDUCED_MOTION) return;
	// Let the greeting play out first, then move through the slides
	slide_timer = setTimeout(function next() {
		if (!root_element.host || !root_element.host.isConnected) return;
		if (!paused && document.visibilityState === "visible") show_slide(slide_index + 1);
		slide_timer = setTimeout(next, SLIDE_MS);
	}, delay || SLIDE_MS);
}

const hero_el = $(".hero");
hero_el.addEventListener("mouseenter", () => (paused = true));
hero_el.addEventListener("mouseleave", () => (paused = false));
hero_el.addEventListener("focusin", () => (paused = true));
hero_el.addEventListener("focusout", () => (paused = false));

function render_skeleton() {
	$(".kpis").innerHTML = Array.from({ length: 4 }, () => `<div class="skeleton"></div>`).join("");
}

function render_actions(actions) {
	const box = $(".actions");
	box.innerHTML = "";
	actions.forEach((a) => {
		const b = document.createElement("button");
		b.className = `btn btn-sm ${a.primary ? "btn-primary" : "btn-default"}`;
		b.textContent = a.label;
		b.addEventListener("click", () => frappe.new_doc(a.doctype));
		box.appendChild(b);
	});
}

function render_kpis(kpis) {
	const box = $(".kpis");
	box.innerHTML = "";
	kpis.forEach((k) => {
		const tile = document.createElement("button");
		const zero = !k.value;
		tile.className = `kpi tone-${k.tone}${zero ? " is-zero" : ""}${
			zero && GOOD_WHEN_ZERO.includes(k.key) ? " good" : ""
		}`;
		tile.innerHTML = `
			<span class="kpi-label">${esc(k.label)}</span>
			<span class="kpi-value">${format_number(k.value, null, 0)}</span>
			<span class="kpi-hint">${esc(k.hint)}</span>`;
		tile.addEventListener("click", () => go(k.route));
		box.appendChild(tile);
	});
}

function render_lifecycle(stages) {
	const box = $(".lifecycle");
	box.innerHTML = "";
	$(".lifecycle-panel").classList.toggle("hidden", !stages.length);
	box.style.gridTemplateColumns = window.innerWidth > 900 ? `repeat(${stages.length}, minmax(0, 1fr))` : "";
	stages.forEach((s) => {
		const li = document.createElement("li");
		li.className = `stage${s.value && s.key !== "kit" ? " busy" : ""}`;
		li.tabIndex = 0;
		li.setAttribute("role", "button");
		li.innerHTML = `
			<div class="stage-dot"></div>
			<div class="stage-label">${esc(s.label)}</div>
			<div class="stage-count"><b>${format_number(s.value, null, 0)}</b> ${esc(s.unit)}</div>`;
		on_activate(li, () => go(s.route));
		box.appendChild(li);
	});
}

function render_setup(steps) {
	const panel = $(".setup-panel");
	panel.classList.toggle("hidden", !steps.length);
	if (!steps.length) return;
	const done = steps.filter((s) => s.done).length;
	$(".setup-progress").textContent = __("{0} of {1} done", [done, steps.length]);
	$(".progress-bar").style.width = `${Math.round((done / steps.length) * 100)}%`;
	const box = $(".setup");
	box.innerHTML = "";
	steps.forEach((s) => {
		const li = document.createElement("li");
		li.className = s.done ? "done" : "";
		li.tabIndex = 0;
		li.innerHTML = `<span class="check"></span><span>${esc(s.label)}</span>`;
		on_activate(li, () => go(s.route));
		box.appendChild(li);
	});
}

function render_rows(selector, rows, make, empty_text) {
	const box = $(selector);
	box.innerHTML = "";
	if (!rows.length) {
		box.innerHTML = `<li class="empty">${esc(empty_text)}</li>`;
		return;
	}
	rows.forEach((r) => {
		const li = document.createElement("li");
		const { html, route, tone } = make(r);
		li.className = `row tone-${tone || "gray"}`;
		li.tabIndex = 0;
		li.innerHTML = `<span class="row-dot"></span><div class="row-body">${html}</div>`;
		on_activate(li, () => go(route));
		box.appendChild(li);
	});
}

function render_week(week) {
	const panel = $(".week-panel");
	const slide = $(".slide-week");
	panel.classList.toggle("hidden", !week);
	slide.classList.toggle("hidden", !week);
	if (!week) return;
	const today = frappe.datetime.get_today();
	const overdue = (week.overdue_before || 0) + (week.overdue_this_week || 0);
	const total = week.due + week.done + (week.overdue_this_week || 0);
	const schedule = (filters) => ({ report: "PPE Inspection Schedule", filters });

	// Slide: the week in figures
	$(".week-headline").textContent = total
		? __("{0} of {1} scheduled checks done", [week.done, total])
		: __("No inspections scheduled this week");
	$(".week-range").textContent = `${frappe.datetime.str_to_user(week.start)} – ${frappe.datetime.str_to_user(week.end)}`;
	const figures = [
		{ n: week.due, label: __("still due"), tone: "orange", route: schedule({ check_status: "Upcoming", from_date: week.start, to_date: week.end }) },
		{ n: week.done, label: __("done"), tone: "green", route: schedule({ check_status: "Done", from_date: week.start, to_date: week.end }) },
		{ n: overdue, label: __("overdue"), tone: "red", route: schedule({ check_status: "Overdue" }) },
	];
	const box = $(".week-figures");
	box.innerHTML = "";
	figures.forEach((f) => {
		const b = document.createElement("button");
		b.className = `figure tone-${f.tone}`;
		b.innerHTML = `<b>${format_number(f.n, null, 0)}</b><span>${esc(f.label)}</span>`;
		b.addEventListener("click", () => go(f.route));
		box.appendChild(b);
	});

	// Panel: Monday to Sunday, counts only; a day opens its inspections in the list (pages at any size)
	$(".week-note").textContent = week.overdue_before ? __("{0} overdue from before this week", [week.overdue_before]) : "";
	const grid = $(".week-grid");
	grid.innerHTML = "";
	week.days.forEach((d) => {
		const total = d.done + d.due + d.overdue;
		const cell = document.createElement("button");
		cell.className = `day${d.date === today ? " is-today" : ""}${d.date < today ? " is-past" : ""}${total ? "" : " is-empty"}`;
		const date = frappe.datetime.str_to_obj(d.date);
		const pct = total ? Math.round((d.done / total) * 100) : 0;
		const stat = (n, label, tone) => (n ? `<span class="day-stat tone-${tone}"><b>${format_number(n, null, 0)}</b> ${esc(label)}</span>` : "");
		cell.innerHTML = `
			<div class="day-head"><span>${esc(date.toLocaleDateString(undefined, { weekday: "short" }))}</span><b>${date.getDate()}</b></div>
			${
				total
					? `<div class="day-total">${format_number(total, null, 0)}</div>
						<div class="day-bar"><span style="width:${pct}%"></span></div>
						<div class="day-stats">${stat(d.done, __("done"), "green")}${stat(d.due, __("due"), "blue")}${stat(d.overdue, __("overdue"), "red")}</div>`
					: `<div class="day-empty">${esc(__("None scheduled"))}</div>`
			}`;
		if (total) {
			cell.title = __("Open the {0} inspections scheduled for this day", [total]);
			cell.addEventListener("click", () =>
				go({ list: "PPE Inspection", filters: { inspection_type: "Scheduled Check", scheduled_date: d.date, docstatus: ["<", 2] } })
			);
		} else {
			cell.disabled = true;
		}
		grid.appendChild(cell);
	});
}

function attention_line(a) {
	return `<span class="att-count tone-${a.tone}">${format_number(a.count, null, 0)}</span><span class="att-title">${esc(a.title)}</span>`;
}

function render_attention_slide(items) {
	const slide = $(".slide-attention");
	slide.classList.toggle("hidden", !items.length);
	const total = items.reduce((n, a) => n + a.count, 0);
	$(".attention-headline").textContent = __("{0} items need a decision or follow-up", [format_number(total, null, 0)]);
	const box = $(".attention-mini");
	box.innerHTML = "";
	items.slice(0, 4).forEach((a) => {
		const li = document.createElement("li");
		li.tabIndex = 0;
		li.innerHTML = attention_line(a);
		on_activate(li, () => go(a.route));
		box.appendChild(li);
	});
}

function render(data) {
	set_sky();
	$(".greeting").innerHTML = greeting(data.user);
	const waiting = data.kpis
		.filter((k) => GOOD_WHEN_ZERO.includes(k.key))
		.reduce((sum, k) => sum + (k.value || 0), 0);
	$(".summary").textContent = waiting
		? __("{0} items across PPE need a decision or follow-up.", [waiting])
		: __("Everything is up to date. Nothing is waiting on you.");

	render_actions(data.actions || []);
	render_kpis(data.kpis || []);
	render_lifecycle(data.lifecycle || []);
	render_setup(data.setup || []);
	render_rows(
		".attention",
		data.attention || [],
		(a) => ({
			tone: a.tone,
			route: a.route,
			html: `<div class="row-title att-row">${attention_line(a)}</div>`,
		}),
		__("Nothing overdue or waiting for approval.")
	);
	render_rows(
		".activity",
		data.activity || [],
		(a) => ({
			route: a.reference_doctype ? { form: a.reference_doctype, name: a.reference_name } : null,
			html: `<div class="row-title"><b>${esc(a.event)}</b>${
				a.employee_name ? " · " + esc(a.employee_name) : ""
			}${a.item_code ? " · " + esc(a.item_code) : ""}</div>
				<div class="row-sub">${esc(a.user_name)} · ${esc(frappe.datetime.prettyDate(a.timestamp))}</div>`,
		}),
		__("No activity recorded yet.")
	);
	$(".activity-panel").classList.toggle("hidden", !data.can_view_activity);
	render_week(data.week);
	render_attention_slide(data.attention || []);
	render_dots();
	$(".updated").textContent = __("Updated {0}", [frappe.datetime.prettyDate(frappe.datetime.now_datetime())]);
}

function load() {
	return frappe
		.xcall("upande_ppe.ppe_management.home.get_home_data")
		.then(render)
		.catch(() => {
			$(".kpis").innerHTML = `<div class="empty">${esc(__("Could not load PPE figures. Try Refresh."))}</div>`;
		});
}

$(".refresh").addEventListener("click", load);
$(".view-log").addEventListener("click", () => frappe.set_route("query-report", "PPE Audit Log"));
$(".open-calendar").addEventListener("click", () => frappe.set_route("List", "PPE Inspection", "Calendar"));

render_skeleton();
// The first data load starts the slideshow once the greeting has had its moment
load().then(() => start_slideshow(6000));

// Keep the figures fresh while the page is open and visible
const timer = setInterval(() => {
	if (!root_element.host || !root_element.host.isConnected) return clearInterval(timer);
	if (document.visibilityState === "visible") load();
}, 5 * 60 * 1000);
