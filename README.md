## PPE Management

PPE Management runs the whole life of personal protective equipment (PPE) on ERPNext v16 and HRMS:

- what each employee is entitled to;
- requesting, approving and issuing PPE;
- the employee's acknowledgement;
- inspection, cleaning and repair;
- replacement and returning the old item;
- cost recovery, disposal and exit clearance.

Every item an employee holds is a line on a **PPE Assignment**. Stock moves through standard Stock Entries and Material Requests, and deductions go through standard Additional Salary, so PPE cost always reconciles with stock and the GL.

---

### Contents

1. [Requirements](#requirements)
2. [Installation](#installation)
3. [First-time setup](#first-time-setup)
4. [Day-to-day use](#day-to-day-use)
5. [Reports and the PPE home page](#reports-and-the-ppe-home-page)
6. [Accounting and cost centers](#accounting-and-cost-centers)
7. [Permissions](#permissions)
8. [Updating the app](#updating-the-app)
9. [Uninstalling](#uninstalling)
10. [Development](#development)

---

### Requirements

- Frappe and ERPNext v16, and HRMS v16.
- `upande_stores`, which adds the Employee field to Material Request and Stock Entry lines.
- `upande_ta`, only if you switch on biometric acknowledgement.
- An outgoing Email Account, if you want emails (Follow via Email).

### Installation

```bash
cd ~/frappe-bench
bench get-app https://github.com/jeniOko/upande_ppe.git --branch version-16
bench --site <site> install-app upande_ppe
bench --site <site> migrate
bench build --app upande_ppe
```

The first install creates the following starting content. After that it is yours to edit, rename or delete; updates never change it.

| Created | Notes |
| --- | --- |
| Stock Entry Types | PPE Issue, PPE Return, PPE Disposal Collection, PPE Disposal, PPE Repair Materials |
| Salary Component | PPE Deduction, used only if you switch on cost recovery |
| Replacement reasons | End of Life, Wear and Tear, Lost, Stolen, Damaged Through Negligence, and others, in PPE Settings |
| Email templates | Approval request, approved / rejected, approver changed |
| Print formats | Issue Acknowledgement, PPE Card, Show-Cause Letters, Cost Recovery Consent Forms, Clearance Form; they print on your Letter Head |

The app creates no roles of its own. It uses ERPNext and HRMS roles; see [Permissions](#permissions).

---

### First-time setup

Open **PPE Settings** from the PPE workspace. Every feature switch starts **off**, so you can go live one step at a time. The checklist on the PPE home page shows what is still missing.

1. **General**
   - Add the **PPE Item Groups**. Items in these groups, and in groups under them, are PPE.
   - Optional: **Restrict PPE Items to PPE Route** blocks issuing PPE except through PPE documents. Transfers between warehouses or branches, receipts and purchases are not affected. A bypass role can be allowed through.
2. **Company Defaults**: add one row per company with:
   - Issue Warehouse and Disposal Warehouse;
   - PPE Expense Account and the default Cost Center;
   - the two recovery accounts, if you will use cost recovery;
   - the PPE Policy (a Terms and Conditions record) that employees acknowledge.
3. **PPE Kits**: what each group of employees is entitled to.
   - Match on department, designation, branch, employment type and gender; the most specific matching kit wins.
   - A kit with only Company filled in is the company-wide base, merged under the matched kit.
   - For a sized item, such as boots, list the template item; the size is picked on the assignment.
4. **PPE Approvers**, set as in HRMS for leave approvers:
   - **Department > PPE Approver** table: the first row is the default.
   - **Employee > PPE Approver**: overrides the department.
   - Tick *PPE Approver Mandatory in PPE Assignment* to require one.
5. **Issue & Replacement**
   - **Store Requests:** *Material Request on Approval* and *Purchase Material Request on Shortage* can be *Create and Submit*, *Create as Draft* or *Do Not Create*. *Warehouse per Item Row* lets each line come from its own warehouse.
   - **Email Templates:** choose the templates the Follow via Email messages use.
   - **Early Replacement Warning:** flags replacements made before this share of the item's life has passed.
   - **Opening Entries:** *Allow Opening Entries* lets you record PPE already issued before go-live. Switch it off once the offline records are in.
6. **Acknowledgement**: before or after issue, the window in days, and biometric acknowledgement (needs `upande_ta`).
7. **Inspection**
   - Tick *Auto-create Inspection Schedule on Issue* to plan checks at a share of each item's lifespan. For example, 25% checks a 1-year item at 3, 6 and 9 months.
   - **PPE Inspection Templates** hold the checklists:
     - Set an Item Group, or one Item when an item needs its own checklist; an item covers all its sizes.
     - An item's own template is used before the group's default.
     - Without a template, the item is judged as a whole.
8. **Cleaning & Repair**
   - Switch on PPE Cleaning and PPE Repair when you need them.
   - Set the non-stock **Repair Service Item** and **Disposal Service Item**, used when procurement buys those services.
9. **Cost Recovery**: leave this **off** unless HR or legal has approved it. OSHA 2007 s.6 bars deductions for PPE provided under the Act. When it is on:
   - charges apply only to loss or damage through the employee's own fault;
   - each charge needs a show-cause step and signed consent (Employment Act s.19).
10. **Exit Clearance**
    - *Auto-create Exit Clearance*: drafts a clearance when an Employee Separation is raised, a relieving date is set or the employee is marked Left.
    - **HR Activities**: type the name, or part of the name, of the activity in your Employee Onboarding and Employee Separation templates that PPE completes, for example *PPE Issue* or *PPE Clearance*. The app then moves that activity's task to Working and Completed. Leave these blank and onboarding and separation are not touched.

Optional: in **Print Settings**, choose your Letter Head. All PPE print formats use it.

---

### Day-to-day use

#### Requesting and approving PPE (PPE Assignment)

1. Create a **PPE Assignment** and pick the employee. The type is one of:
   - **Initial Issue:** a new employee's kit;
   - **Additional Issue:** something extra;
   - **Replacement:** replaces items the employee holds;
   - **Temporary Cover:** lent while their own item is in repair.
2. For Initial and Additional Issue, the employee's matched **PPE Kit** fills the items.
   - Pick sizes where asked.
   - To use another kit, choose it in the PPE Kit field. After the first save it asks for a reason and logs the change.
   - Replacements do not use a kit: use **Get > Current Holdings to Replace**.
3. Save. The PPE Approver is notified. While it waits, the approver sees a short **Check before approving** table: lines over the kit, early replacements, and lines that may be charged.
4. The approver clicks **Approve** (green) or **Reject** (red, with a reason). Approving submits the request and raises the Material Request for the store.
5. If the size is wrong at the store, use **Actions > Change Size**. Another size of the same approved item needs no new approval.

The **% Issued** and **% Returned** bars in the list show how far each request has gone.

#### Issuing

From the approved assignment, **Create > Issue PPE (Stock Entry)** opens the issue for the store to submit. On a PPE Material Request, **Create > PPE Issue** does the same; ERPNext's own "Issue Material" is hidden there.

Issuing does the following:
- sets the issue and expiry dates, value and status of each line;
- plans its inspections, if switched on;
- marks the employee's onboarding PPE activity Completed once everything is issued.

#### Acknowledgement

On the assignment, the **Acknowledgement** menu has:
- **Print Form** and **Email Form**: the acknowledgement form, QR-coded and on your Letter Head;
- **Record Response**: whether the employee **accepts the PPE** or **raises concerns** (with the concerns written down), signed either on the printed form (attach the scan) or on screen.

A biometric punch on the issue entry can acknowledge automatically. If the employee raised concerns, they can accept later through Record Response, or return the PPE.

#### Returns

- **Create > Return PPE**:
  - Hands back items issued on this assignment, partly or fully.
  - For each item, choose the warehouse it goes into, or send it for disposal.
- **Create > Return of Old PPE** is for a Replacement, before or after the new PPE is issued:
  1. Pick the old items and what happens to them: Send for Disposal, Return to Store, or Not Returned.
  2. A draft Stock Entry opens. Delete or lower anything that was not actually brought back, then submit.
  3. **Old Item Collected** on the line is ticked only when the old item is really received.
- After a replacement is issued, the store keeper is taken straight to a draft collection of the old items expected back. Anything left out stays open for Return of Old PPE later.

#### Inspection (PPE Inspection)

- **Standard Check**:
  - Covers everything the employee holds, item by item: Condition, Recommended Action, Remarks.
  - Items to replace go into one draft Replacement; items to repair go into one PPE Repair.
- **Scheduled Check**: one item against its template's checkpoints, on its due date.
- **Every row needs a Condition before submitting.** Use *Not Presented* for an item the employee cannot show, and *Not Applicable* for a checkpoint that does not apply.
- If no inspector is set, submitting asks whether you are the inspector, or for their payroll number.

#### Cleaning and repair

- **PPE Cleaning**:
  - Collect with **Get Employees**, filtered by department, designation, Item Group or Item.
  - Record defects at pick-up and return.
  - A **PPE Cleaning Roster** drafts cleanings on a weekly, fortnightly or monthly cycle.
- **PPE Repair**:
  - One repair per employee, so its cost can be recovered from them.
  - Use **Add PPE** to pick their items. A temporary cover can be lent meanwhile.
  - External repairs: one service request can cover several repairs. Use **Request Repair Service** from the list.

#### Exit clearance (PPE Exit Clearance)

1. A clearance lists everything a leaver holds. Submit it, then use **Receive Returned PPE** each time items come back.
   - Items can come back over several receipts, and partly.
   - Each item can be returned to store, sent for disposal, marked Not Returned or, by a charge approver, written off.
2. Its status shows where things stand:

   | Status | Meaning |
   | --- | --- |
   | Pending Return / Partly Returned | Items still to come back |
   | Pending Recovery | Something was not returned and is waiting on cost recovery or a write-off |
   | Cleared | Everything returned, written off or paid for |
   | Closed | Closed by **Actions > Close Clearance** (with a reason) when the employee will not return or pay. Any charge stays open, for example for the final settlement |

3. When it is Cleared or Closed, the Employee Separation's PPE activity is completed. For a closed clearance, a note on the Separation lists what is outstanding.

#### Disposal (PPE Disposal)

- **Get Items** pulls what has been collected into the disposal warehouse.
- To buy the disposal service, use **Create > Disposal Service Request**. It follows the normal Request for Quotation → Purchase Order → Receipt → Invoice path, and the Disposer is filled in from the Purchase Order's supplier.
- On submit, the items leave the disposal warehouse in one zero-value stock entry.

#### Many employees at once (Bulk PPE Assignment)

Fill employees and their kits with **Get > Employees and Kits**, or pick due replacements. One approval creates one assignment per employee and one consolidated Material Request.

---

### Reports and the PPE home page

The **PPE** workspace home page shows:
- today's figures, each linking to the matching list;
- this week's inspections;
- a lifecycle view of what is waiting at each step;
- the setup checklist.

| Report | Answers |
| --- | --- |
| Employee PPE Holdings | Who holds what, and its status |
| PPE Compliance | Who is missing mandatory kit items or has expired items |
| Pending Issues | Approved but not yet issued |
| PPE Inspection Schedule | Overdue, upcoming and completed inspections |
| Replacement Analysis | Replacements by reason, item and department |
| PPE Cost | PPE cost by item, department or employee |
| Cleaning Register / Repair Register | Out-and-back history, defects and cost |
| Disposal Register | What was disposed of, how and when |
| Exit Clearance Status | Leavers' clearances and what is outstanding |
| PPE Audit Log | Every PPE event: who, when, from and to status, and the source document |

Every report can be filtered by **Item Group** and **Item**. Only PPE groups and items are offered, and a sized item covers all its sizes.

---

### Accounting and cost centers

- **Expense:** PPE is expensed on issue to the company's PPE Expense Account. The disposal warehouse tracks quantity only.
- **Cost center:** PPE cost goes to the employee's **Payroll Cost Center**. If that is empty, it uses their **Department's Payroll Cost Center** (both are HRMS fields), then the PPE Settings default for the company, then the company default. This applies to assignments, issue and return entries, repair requests and recovery journal entries.
- **Accounting Dimensions:** dimensions are added to PPE documents and carried onto the stock entries, including dimensions created after install.
- **Links back to PPE documents:** Material Requests and Stock Entries made by PPE documents link back to them on each line (PPE Document). You can only cancel such an entry from its PPE document, so stock and holdings never drift apart.

### Permissions

Permissions use the standard ERPNext and HRMS roles: HR Manager, HR User, Stock Manager, Stock User and Auditor. The code checks permissions, never role names, so you can change who does what in **Role Permission Manager**. Only the PPE Approver can approve or reject a request, and nobody can approve their own.

### Updating the app

```bash
bench update --apps upande_ppe     # or: git pull in apps/upande_ppe
bench --site <site> migrate
bench build --app upande_ppe
```

An update only refreshes what the code needs: custom fields, the PPE stock entry types, accounting dimensions and the PPE home page. It **never** changes your PPE Settings, email templates, print formats, replacement reasons, kits or approvers. If you deleted something, an update does not bring it back.

### Uninstalling

```bash
bench --site <site> backup --with-files                    # PPE records are evidence; keep a copy
bench --site <site> execute upande_ppe.uninstall.preview   # read-only: what will be removed
bench --site <site> uninstall-app upande_ppe
bench remove-app upande_ppe                                # only once no site uses it
```

Uninstalling removes the PPE DocTypes and everything the app added to the site:
- custom fields, including their database columns;
- comments, versions, shares and customisations on PPE documents;
- links pointing at removed PPE records;
- the roles, stock entry types and salary component that install created.

Attachments on PPE documents are zipped to `private/backups/` first.

Accounting, stock and payroll history is never deleted. A stock entry type or salary component still used by that history is disabled instead of deleted. Use `uninstall-app --dry-run` to see the preview without changing anything.

---

### Development

DocType and report definitions are generated from two files in `dev/`:

```bash
python3 dev/doctype_spec.py    # writes the DocType JSON
python3 dev/report_spec.py     # writes reports, print formats, number cards, workspace and sidebar
bench --site <site> migrate
```

Controllers and form scripts are only stubbed when missing; the generators never overwrite hand-written code.

This app uses `pre-commit` for formatting and linting:

```bash
cd apps/upande_ppe
pre-commit install
```

### License

MIT
