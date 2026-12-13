async function apiRequest(url, options = {}) {
    const requestOptions = {
        credentials: "same-origin",
        ...options
    };
    const method = (requestOptions.method || "GET").toUpperCase();
    if (!["GET", "HEAD", "OPTIONS"].includes(method)) {
        const tokenElement = document.querySelector('meta[name="csrf-token"]');
        if (tokenElement && tokenElement.content) {
            const headers = new Headers(requestOptions.headers || {});
            headers.set("X-CSRF-Token", tokenElement.content);
            requestOptions.headers = headers;
        }
    }

    const response = await fetch(url, requestOptions);

    const contentType = response.headers.get("content-type") || "";
    if (!contentType.includes("application/json")) {
        if (!response.ok) {
            throw new Error("The server returned an invalid response.");
        }
        return response;
    }

    const result = await response.json();
    if (!response.ok || result.success === false) {
        const error = new Error(result.message || "Request failed.");
        error.status = response.status;
        throw error;
    }
    return result;
}

function showMessage(elementId, message, success = false) {
    const element = document.getElementById(elementId);
    if (!element) return;
    element.textContent = message;
    element.className = success ? "message success" : "message error";
}

function setLoading(visible, text) {
    const overlay = document.getElementById("loadingOverlay");
    const label = document.getElementById("loadingText");
    if (!overlay) return;
    if (label && text) label.textContent = text;
    overlay.hidden = !visible;
}

function escapeHTML(value) {
    return String(value ?? "").replace(/[&<>"']/g, character => ({
        "&": "&amp;",
        "<": "&lt;",
        ">": "&gt;",
        '"': "&quot;",
        "'": "&#039;"
    })[character]);
}

function todayISO() {
    const now = new Date();
    const month = String(now.getMonth() + 1).padStart(2, "0");
    const day = String(now.getDate()).padStart(2, "0");
    return `${now.getFullYear()}-${month}-${day}`;
}

async function logout() {
    try {
        await apiRequest("/api/auth/logout", { method: "POST" });
    } catch (error) {
        // The session is cleared locally even if the server was already logged out.
    }
    window.location.href = "/login";
}

function fillSelect(select, items, labelBuilder, placeholder) {
    if (!select) return;
    const current = select.value;
    if (!items.length) {
        select.innerHTML = `<option value="">${escapeHTML(placeholder || "Nothing available yet")}</option>`;
        return;
    }
    select.innerHTML = items.map(item => {
        const value = item.value;
        const label = labelBuilder(item);
        return `<option value="${escapeHTML(value)}">${escapeHTML(label)}</option>`;
    }).join("");
    if (current && [...select.options].some(option => option.value === current)) {
        select.value = current;
    }
}

let cachedClassrooms = [];
let cachedSubjects = [];
let cachedStudents = [];

async function loadTeacher() {
    const badge = document.getElementById("teacherBadge");
    const sidebar = document.getElementById("sidebarTeacher");
    if (!badge && !sidebar) return null;
    const result = await apiRequest("/api/auth/me");
    const name = result.data.name || "Teacher";
    if (badge) badge.textContent = name;
    if (sidebar) sidebar.textContent = name;
    return result.data;
}

async function ensureClassrooms() {
    if (cachedClassrooms.length) return cachedClassrooms;
    const result = await apiRequest("/api/classrooms");
    cachedClassrooms = result.data.classrooms || [];
    return cachedClassrooms;
}

async function ensureSubjects() {
    if (cachedSubjects.length) return cachedSubjects;
    const result = await apiRequest("/api/subjects");
    cachedSubjects = result.data.subjects || [];
    return cachedSubjects;
}

function classroomOptions(classrooms) {
    return classrooms.map(room => ({
        value: room.classroom_id,
        label: `${room.classroom_name}${room.section ? " · " + room.section : ""}`
    }));
}

function subjectsForClassroom(classroomId) {
    return cachedSubjects.filter(subject => String(subject.classroom_id) === String(classroomId));
}

function fillSubjectSelect(select, classroomId) {
    const subjects = subjectsForClassroom(classroomId).map(subject => ({
        value: subject.subject_id,
        label: `${subject.subject_name} (${subject.subject_code})`
    }));
    fillSelect(select, subjects, item => item.label, "Link a subject first");
}

/* LOGIN AND REGISTRATION */

const loginForm = document.getElementById("loginForm");
if (loginForm) {
    loginForm.addEventListener("submit", async (event) => {
        event.preventDefault();
        const button = document.getElementById("loginButton");
        button.disabled = true;
        button.textContent = "Signing in...";
        try {
            const result = await apiRequest("/api/auth/login", {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({
                    email: document.getElementById("email").value.trim(),
                    password: document.getElementById("password").value
                })
            });
            window.location.href = result.data.teacher.role === "administrator"
                ? "/admin/dashboard"
                : "/dashboard";
        } catch (error) {
            showMessage("loginMessage", error.message);
        } finally {
            button.disabled = false;
            button.textContent = "Sign in";
        }
    });

    document.getElementById("showRegister").addEventListener("click", () => {
        document.getElementById("loginCard").hidden = true;
        document.getElementById("registerCard").hidden = false;
    });
    document.getElementById("showLogin").addEventListener("click", () => {
        document.getElementById("registerCard").hidden = true;
        document.getElementById("loginCard").hidden = false;
    });
}

const registerForm = document.getElementById("registerForm");
if (registerForm) {
    registerForm.addEventListener("submit", async (event) => {
        event.preventDefault();
        const button = document.getElementById("registerButton");
        button.disabled = true;
        try {
            const result = await apiRequest("/api/auth/register", {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({
                    name: document.getElementById("registerName").value.trim(),
                    email: document.getElementById("registerEmail").value.trim(),
                    password: document.getElementById("registerPassword").value
                })
            });
            showMessage("registerMessage", result.message, true);
            registerForm.reset();
        } catch (error) {
            showMessage("registerMessage", error.message);
        } finally {
            button.disabled = false;
        }
    });
}

/* ADMINISTRATOR */

async function prepareAdminStudents() {
    const form = document.getElementById("adminStudentForm");
    if (!form) return;
    try {
        const result = await apiRequest("/api/classrooms");
        cachedClassrooms = result.data.classrooms || [];
        fillSelect(
            document.getElementById("adminStudentClassroom"),
            classroomOptions(cachedClassrooms),
            item => item.label,
            "Create a classroom first"
        );
        await loadAdminStudents();
    } catch (error) {
        showMessage("adminStudentMessage", error.message);
    }
    form.addEventListener("submit", async event => {
        event.preventDefault();
        const button = document.getElementById("adminStudentButton");
        button.disabled = true;
        setLoading(true, "Creating the face embedding...");
        try {
            const result = await apiRequest("/api/students", {
                method: "POST",
                body: new FormData(form)
            });
            showMessage("adminStudentMessage", result.message, true);
            form.reset();
            await loadAdminStudents();
        } catch (error) {
            showMessage("adminStudentMessage", error.message);
        } finally {
            button.disabled = false;
            setLoading(false);
        }
    });

    document.getElementById("adminStudentSelect").addEventListener("change", () => {
        const student = adminStudents.find(item =>
            String(item.student_id) === document.getElementById("adminStudentSelect").value
        );
        if (!student) return;
        document.getElementById("adminStudentEditName").value = student.name;
        document.getElementById("adminStudentEditUsn").value = student.usn;
        document.getElementById("adminStudentEditClassroom").value = student.classroom_id;
        document.getElementById("adminStudentEditSemester").value = student.semester || "";
    });

    document.getElementById("adminStudentEdit").addEventListener("submit", async event => {
        event.preventDefault();
        const studentId = document.getElementById("adminStudentSelect").value;
        try {
            const result = await apiRequest(`/api/students/${encodeURIComponent(studentId)}`, {
                method: "PUT",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({
                    name: document.getElementById("adminStudentEditName").value.trim(),
                    usn: document.getElementById("adminStudentEditUsn").value.trim(),
                    classroom_id: Number(document.getElementById("adminStudentEditClassroom").value),
                    semester: document.getElementById("adminStudentEditSemester").value.trim()
                })
            });
            showMessage("adminStudentEditMessage", result.message, true);
            await loadAdminStudents();
        } catch (error) {
            showMessage("adminStudentEditMessage", error.message);
        }
    });

    document.getElementById("adminStudentPhoto").addEventListener("submit", async event => {
        event.preventDefault();
        const studentId = document.getElementById("adminStudentPhotoSelect").value;
        const fileInput = document.getElementById("adminStudentReplacementPhoto");
        if (!fileInput.files.length) {
            showMessage("adminStudentPhotoMessage", "Choose a replacement reference photo.");
            return;
        }
        const formData = new FormData();
        formData.append("reference_photo", fileInput.files[0]);
        formData.append("consent", document.getElementById("adminStudentPhotoConsent").checked ? "yes" : "");
        setLoading(true, "Replacing the face embedding...");
        try {
            const result = await apiRequest(`/api/students/${encodeURIComponent(studentId)}/photo`, {
                method: "POST",
                body: formData
            });
            showMessage("adminStudentPhotoMessage", result.message, true);
            document.getElementById("adminStudentPhoto").reset();
            await loadAdminStudents();
        } catch (error) {
            showMessage("adminStudentPhotoMessage", error.message);
        } finally {
            setLoading(false);
        }
    });

    document.getElementById("adminStudentTable").addEventListener("click", async event => {
        const editButton = event.target.closest("[data-admin-edit-student]");
        if (editButton) {
            document.getElementById("adminStudentSelect").value = editButton.dataset.adminEditStudent;
            document.getElementById("adminStudentSelect").dispatchEvent(new Event("change"));
            document.getElementById("adminStudentSelect").scrollIntoView({ behavior: "smooth" });
            return;
        }
        const deleteButton = event.target.closest("[data-admin-delete-student]");
        if (!deleteButton) return;
        if (!window.confirm("Delete this student and stored enrollment photo data? Attendance history will be preserved and student deletion is blocked if history exists.")) return;
        try {
            const result = await apiRequest(`/api/students/${encodeURIComponent(deleteButton.dataset.adminDeleteStudent)}`, {
                method: "DELETE"
            });
            showMessage("adminStudentMessage", result.message, true);
            await loadAdminStudents();
        } catch (error) {
            showMessage("adminStudentMessage", error.message);
        }
    });
}

let adminStudents = [];

async function loadAdminStudents() {
    const table = document.getElementById("adminStudentTable");
    if (!table) return;
    try {
        const result = await apiRequest("/api/students");
        const students = result.data.students || [];
        adminStudents = students;
        fillSelect(
            document.getElementById("adminStudentSelect"),
            students.map(student => ({
                value: student.student_id,
                label: `${student.name} (${student.usn})`
            })),
            item => item.label,
            "No students"
        );
        fillSelect(
            document.getElementById("adminStudentPhotoSelect"),
            students.map(student => ({
                value: student.student_id,
                label: `${student.name} (${student.usn})`
            })),
            item => item.label,
            "No students"
        );
        fillSelect(
            document.getElementById("adminStudentEditClassroom"),
            (cachedClassrooms || []).map(room => ({
                value: room.classroom_id,
                label: `${room.classroom_name}${room.section ? " · " + room.section : ""}`
            })),
            item => item.label,
            "No classrooms"
        );
        table.innerHTML = students.length ? students.map(student => `
            <tr>
                <td>${escapeHTML(student.name)}</td>
                <td>${escapeHTML(student.usn)}</td>
                <td>${escapeHTML(student.classroom_name)}${student.section ? " · " + escapeHTML(student.section) : ""}</td>
                <td>${escapeHTML(student.semester || "—")}</td>
                <td>${student.has_embedding ? "Stored" : "Missing"}</td>
                <td>
                    <button type="button" class="btn btn-secondary btn-small" data-admin-edit-student="${student.student_id}">Edit</button>
                    <button type="button" class="btn btn-danger-soft btn-small" data-admin-delete-student="${student.student_id}">Delete</button>
                </td>
            </tr>
        `).join("") : "<tr><td colspan='6'>No students registered.</td></tr>";
    } catch (error) {
        table.innerHTML = `<tr><td colspan='6'>${escapeHTML(error.message)}</td></tr>`;
    }
}

async function prepareAdminClassrooms() {
    const createForm = document.getElementById("adminClassroomCreate");
    if (!createForm) return;
    await loadAdminClassrooms();

    createForm.addEventListener("submit", async event => {
        event.preventDefault();
        try {
            const result = await apiRequest("/api/classrooms", {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({
                    classroom_name: document.getElementById("adminClassroomName").value.trim(),
                    section: document.getElementById("adminClassroomSection").value.trim()
                })
            });
            showMessage("adminClassroomMessage", result.message, true);
            createForm.reset();
            await loadAdminClassrooms();
        } catch (error) {
            showMessage("adminClassroomMessage", error.message);
        }
    });

    document.getElementById("adminClassroomSelect").addEventListener("change", () => {
        const room = cachedClassrooms.find(item => String(item.classroom_id) === document.getElementById("adminClassroomSelect").value);
        if (!room) return;
        document.getElementById("adminClassroomEditName").value = room.classroom_name;
        document.getElementById("adminClassroomEditSection").value = room.section || "";
    });
    document.getElementById("adminClassroomEdit").addEventListener("submit", async event => {
        event.preventDefault();
        const classroomId = document.getElementById("adminClassroomSelect").value;
        try {
            const result = await apiRequest(`/api/classrooms/${encodeURIComponent(classroomId)}`, {
                method: "PUT",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({
                    classroom_name: document.getElementById("adminClassroomEditName").value.trim(),
                    section: document.getElementById("adminClassroomEditSection").value.trim()
                })
            });
            showMessage("adminClassroomMessage", result.message, true);
            await loadAdminClassrooms();
        } catch (error) {
            showMessage("adminClassroomMessage", error.message);
        }
    });
    document.getElementById("adminClassroomTable").addEventListener("click", async event => {
        const button = event.target.closest("[data-delete-classroom]");
        if (!button) return;
        if (!window.confirm("Delete this classroom if it has no students, assignments or attendance history?")) return;
        try {
            const result = await apiRequest(`/api/classrooms/${encodeURIComponent(button.dataset.deleteClassroom)}`, {
                method: "DELETE"
            });
            showMessage("adminClassroomMessage", result.message, true);
            await loadAdminClassrooms();
        } catch (error) {
            showMessage("adminClassroomMessage", error.message);
        }
    });
}

async function loadAdminClassrooms() {
    const table = document.getElementById("adminClassroomTable");
    if (!table) return;
    try {
        const result = await apiRequest("/api/classrooms");
        cachedClassrooms = result.data.classrooms || [];
        fillSelect(
            document.getElementById("adminClassroomSelect"),
            classroomOptions(cachedClassrooms),
            item => item.label,
            "No classrooms"
        );
        table.innerHTML = cachedClassrooms.length ? cachedClassrooms.map(room => `
            <tr><td>${room.classroom_id}</td><td>${escapeHTML(room.classroom_name)}</td><td>${escapeHTML(room.section || "—")}</td><td>${room.student_count}</td><td><button type="button" class="btn btn-danger-soft btn-small" data-delete-classroom="${room.classroom_id}">Delete</button></td></tr>
        `).join("") : "<tr><td colspan='5'>No classrooms.</td></tr>";
    } catch (error) {
        showMessage("adminClassroomMessage", error.message);
    }
}

let adminSubjects = [];
async function prepareAdminSubjects() {
    const createForm = document.getElementById("adminSubjectCreate");
    if (!createForm) return;
    await loadAdminSubjects();
    createForm.addEventListener("submit", async event => {
        event.preventDefault();
        try {
            const result = await apiRequest("/api/subjects", {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({
                    subject_name: document.getElementById("adminSubjectName").value.trim(),
                    subject_code: document.getElementById("adminSubjectCode").value.trim()
                })
            });
            showMessage("adminSubjectMessage", result.message, true);
            createForm.reset();
            await loadAdminSubjects();
        } catch (error) {
            showMessage("adminSubjectMessage", error.message);
        }
    });
    document.getElementById("adminSubjectSelect").addEventListener("change", () => {
        const subject = adminSubjects.find(item => String(item.subject_id) === document.getElementById("adminSubjectSelect").value);
        if (!subject) return;
        document.getElementById("adminSubjectEditName").value = subject.subject_name;
        document.getElementById("adminSubjectEditCode").value = subject.subject_code;
    });
    document.getElementById("adminSubjectEdit").addEventListener("submit", async event => {
        event.preventDefault();
        const subjectId = document.getElementById("adminSubjectSelect").value;
        try {
            const result = await apiRequest(`/api/subjects/${encodeURIComponent(subjectId)}`, {
                method: "PUT",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({
                    subject_name: document.getElementById("adminSubjectEditName").value.trim(),
                    subject_code: document.getElementById("adminSubjectEditCode").value.trim()
                })
            });
            showMessage("adminSubjectMessage", result.message, true);
            await loadAdminSubjects();
        } catch (error) {
            showMessage("adminSubjectMessage", error.message);
        }
    });
    document.getElementById("adminSubjectTable").addEventListener("click", async event => {
        const button = event.target.closest("[data-delete-subject]");
        if (!button) return;
        if (!window.confirm("Delete this subject if it has no assignments or attendance history?")) return;
        try {
            const result = await apiRequest(`/api/subjects/${encodeURIComponent(button.dataset.deleteSubject)}`, {
                method: "DELETE"
            });
            showMessage("adminSubjectMessage", result.message, true);
            await loadAdminSubjects();
        } catch (error) {
            showMessage("adminSubjectMessage", error.message);
        }
    });
}

async function loadAdminSubjects() {
    const table = document.getElementById("adminSubjectTable");
    if (!table) return;
    try {
        const result = await apiRequest("/api/subjects");
        adminSubjects = result.data.subjects || [];
        fillSelect(
            document.getElementById("adminSubjectSelect"),
            adminSubjects.map(subject => ({ value: subject.subject_id, label: `${subject.subject_name} (${subject.subject_code})` })),
            item => item.label,
            "No subjects"
        );
        table.innerHTML = adminSubjects.length ? adminSubjects.map(subject =>
            `<tr><td>${subject.subject_id}</td><td>${escapeHTML(subject.subject_name)}</td><td>${escapeHTML(subject.subject_code)}</td><td><button type="button" class="btn btn-danger-soft btn-small" data-delete-subject="${subject.subject_id}">Delete</button></td></tr>`
        ).join("") : "<tr><td colspan='4'>No subjects.</td></tr>";
    } catch (error) {
        showMessage("adminSubjectMessage", error.message);
    }
}

function bindAdminAssignmentEvents() {
    const form = document.getElementById("adminAssignmentForm");
    if (!form || form.dataset.handlersBound) return;
    form.dataset.handlersBound = "true";

    form.addEventListener("submit", async event => {
        event.preventDefault();
        try {
            const result = await apiRequest("/api/admin/assignments", {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({
                    teacher_id: Number(document.getElementById("adminAssignmentTeacher").value),
                    classroom_id: Number(document.getElementById("adminAssignmentClassroom").value),
                    subject_id: Number(document.getElementById("adminAssignmentSubject").value)
                })
            });
            showMessage("adminAssignmentMessage", result.message, true);
            await loadAdminAssignments();
        } catch (error) {
            showMessage("adminAssignmentMessage", error.message);
        }
    });
    document.getElementById("adminAssignmentSelect").addEventListener("change", () => {
        const assignment = adminAssignments.find(item =>
            String(item.assignment_id) === document.getElementById("adminAssignmentSelect").value
        );
        if (!assignment) return;
        document.getElementById("adminAssignmentEditTeacher").value = assignment.teacher_id;
        document.getElementById("adminAssignmentEditClassroom").value = assignment.classroom_id;
        document.getElementById("adminAssignmentEditSubject").value = assignment.subject_id;
    });
    document.getElementById("adminAssignmentEdit").addEventListener("submit", async event => {
        event.preventDefault();
        const assignmentId = document.getElementById("adminAssignmentSelect").value;
        try {
            const result = await apiRequest(`/api/admin/assignments/${encodeURIComponent(assignmentId)}`, {
                method: "PUT",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({
                    teacher_id: Number(document.getElementById("adminAssignmentEditTeacher").value),
                    classroom_id: Number(document.getElementById("adminAssignmentEditClassroom").value),
                    subject_id: Number(document.getElementById("adminAssignmentEditSubject").value)
                })
            });
            showMessage("adminAssignmentMessage", result.message, true);
            await loadAdminAssignments();
        } catch (error) {
            showMessage("adminAssignmentMessage", error.message);
        }
    });

    document.getElementById("adminAssignmentTable").addEventListener("click", async event => {
        const button = event.target.closest("[data-remove-assignment]");
        if (!button) return;
        if (!window.confirm("Remove this teacher assignment? Existing attendance records will remain unchanged.")) return;
        try {
            const result = await apiRequest(`/api/admin/assignments/${encodeURIComponent(button.dataset.removeAssignment)}`, {
                method: "DELETE"
            });
            showMessage("adminAssignmentMessage", result.message, true);
            await loadAdminAssignments();
        } catch (error) {
            showMessage("adminAssignmentMessage", error.message);
        }
    });
}

async function loadAdminAssignments() {
    const form = document.getElementById("adminAssignmentForm");
    if (!form) return;
    try {
        const [teacherResult, classroomResult, subjectResult, assignmentResult] = await Promise.all([
            apiRequest("/api/admin/teachers"),
            apiRequest("/api/classrooms"),
            apiRequest("/api/subjects"),
            apiRequest("/api/admin/assignments")
        ]);
        const activeTeachers = (teacherResult.data.teachers || []).filter(teacher => teacher.is_active);
        fillSelect(
            document.getElementById("adminAssignmentTeacher"),
            activeTeachers.map(teacher => ({ value: teacher.teacher_id, label: `${teacher.name} (${teacher.email})` })),
            item => item.label,
            "No active teachers"
        );
        fillSelect(
            document.getElementById("adminAssignmentClassroom"),
            classroomOptions(classroomResult.data.classrooms || []),
            item => item.label,
            "No classrooms"
        );
        fillSelect(
            document.getElementById("adminAssignmentSubject"),
            (subjectResult.data.subjects || []).map(subject => ({
                value: subject.subject_id,
                label: `${subject.subject_name} (${subject.subject_code})`
            })),
            item => item.label,
            "No subjects"
        );
        const activeTeacherOptions = activeTeachers.map(teacher => ({
            value: teacher.teacher_id,
            label: `${teacher.name} (${teacher.email})`
        }));
        fillSelect(
            document.getElementById("adminAssignmentEditTeacher"),
            activeTeacherOptions,
            item => item.label,
            "No active teachers"
        );
        fillSelect(
            document.getElementById("adminAssignmentEditClassroom"),
            classroomOptions(classroomResult.data.classrooms || []),
            item => item.label,
            "No classrooms"
        );
        fillSelect(
            document.getElementById("adminAssignmentEditSubject"),
            (subjectResult.data.subjects || []).map(subject => ({
                value: subject.subject_id,
                label: `${subject.subject_name} (${subject.subject_code})`
            })),
            item => item.label,
            "No subjects"
        );
        renderAdminAssignments(assignmentResult.data.assignments || []);
    } catch (error) {
        showMessage("adminAssignmentMessage", error.message);
    }
}

let adminAssignments = [];

function renderAdminAssignments(assignments) {
    adminAssignments = assignments;
    const table = document.getElementById("adminAssignmentTable");
    if (!table) return;
    table.innerHTML = assignments.length ? assignments.map(assignment => `
        <tr>
            <td>${escapeHTML(assignment.teacher_name)}</td>
            <td>${escapeHTML(assignment.classroom_name)}${assignment.section ? " · " + escapeHTML(assignment.section) : ""}</td>
            <td>${escapeHTML(assignment.subject_name)} (${escapeHTML(assignment.subject_code)})</td>
            <td><button type="button" class="btn btn-danger-soft btn-small" data-remove-assignment="${assignment.assignment_id}">Remove</button></td>
        </tr>
    `).join("") : "<tr><td colspan='4'>No assignments.</td></tr>";
    fillSelect(
        document.getElementById("adminAssignmentSelect"),
        assignments.map(assignment => ({
            value: assignment.assignment_id,
            label: `${assignment.teacher_name} · ${assignment.classroom_name} · ${assignment.subject_name}`
        })),
        item => item.label,
        "No assignments"
    );
}

let adminTeachers = [];

async function loadAdminAccount() {
    const badge = document.getElementById("adminBadge");
    if (!badge) return null;
    const result = await apiRequest("/api/auth/me");
    badge.textContent = result.data.name || "Administrator";
    return result.data;
}

async function loadAdminTeachers() {
    const result = await apiRequest("/api/admin/teachers");
    adminTeachers = result.data.teachers || [];
    return adminTeachers;
}

function renderAdminTeacherTable() {
    const tableBody = document.getElementById("teacherTableBody");
    const search = document.getElementById("teacherSearch");
    const statusFilter = document.getElementById("teacherStatusFilter");
    const count = document.getElementById("teacherTableCount");
    if (!tableBody || !search || !statusFilter) return;

    const searchTerm = search.value.trim().toLowerCase();
    const status = statusFilter.value;
    const filtered = adminTeachers.filter(teacher => {
        const matchesSearch = !searchTerm
            || String(teacher.name).toLowerCase().includes(searchTerm)
            || String(teacher.email).toLowerCase().includes(searchTerm);
        const matchesStatus = status === "all"
            || (status === "active" && teacher.is_active)
            || (status === "inactive" && !teacher.is_active);
        return matchesSearch && matchesStatus;
    });

    if (count) {
        count.textContent = `${filtered.length} teacher${filtered.length === 1 ? "" : "s"}`;
    }
    if (!filtered.length) {
        tableBody.innerHTML = "<tr><td colspan='4'>No matching teachers.</td></tr>";
        return;
    }
    tableBody.innerHTML = filtered.map(teacher => `
        <tr>
            <td>${escapeHTML(teacher.name)}</td>
            <td>${escapeHTML(teacher.email)}</td>
            <td><span class="badge ${teacher.is_active ? "good" : "inactive"}">${teacher.is_active ? "Active" : "Inactive"}</span></td>
            <td>
                <button type="button"
                    class="btn ${teacher.is_active ? "btn-danger-soft" : "btn-secondary"} btn-small teacher-status-action"
                    data-teacher-status="${teacher.teacher_id}"
                    data-is-active="${teacher.is_active ? "false" : "true"}">
                    ${teacher.is_active ? "Deactivate" : "Activate"}
                </button>
            </td>
        </tr>
    `).join("");
}

async function prepareAdminDashboard() {
    const message = document.getElementById("adminDashboardMessage");
    if (!message) return;
    try {
        await loadAdminAccount();
        const teachers = await loadAdminTeachers();
        const activeCount = teachers.filter(teacher => teacher.is_active).length;
        document.getElementById("adminTeacherCount").textContent = teachers.length;
        document.getElementById("adminActiveCount").textContent = activeCount;
        document.getElementById("adminInactiveCount").textContent = teachers.length - activeCount;
        const dashboard = await apiRequest("/api/dashboard");
        const data = dashboard.data;
        if (document.getElementById("adminStudentCount")) {
            document.getElementById("adminStudentCount").textContent = data.student_count || 0;
            document.getElementById("adminClassroomCount").textContent = data.classroom_count || 0;
            document.getElementById("adminSubjectCount").textContent = data.subject_count || 0;
            document.getElementById("adminConfirmedCount").textContent = data.confirmed_sessions || 0;
        }
    } catch (error) {
        showMessage("adminDashboardMessage", error.message);
        if (error.status === 401) window.location.href = "/login";
    }
}

async function prepareAdminTeachers() {
    const createForm = document.getElementById("createTeacherForm");
    const tableBody = document.getElementById("teacherTableBody");
    if (!createForm || !tableBody) return;

    try {
        await loadAdminAccount();
        await loadAdminTeachers();
        renderAdminTeacherTable();
    } catch (error) {
        showMessage("teacherListMessage", error.message);
        if (error.status === 401) window.location.href = "/login";
    }

    createForm.addEventListener("submit", async event => {
        event.preventDefault();
        const button = document.getElementById("createTeacherButton");
        button.disabled = true;
        try {
            const result = await apiRequest("/api/admin/teachers", {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({
                    name: document.getElementById("teacherName").value.trim(),
                    email: document.getElementById("teacherEmail").value.trim(),
                    password: document.getElementById("teacherPassword").value
                })
            });
            showMessage("createTeacherMessage", result.message, true);
            createForm.reset();
            await loadAdminTeachers();
            renderAdminTeacherTable();
        } catch (error) {
            showMessage("createTeacherMessage", error.message);
        } finally {
            button.disabled = false;
        }
    });

    document.getElementById("teacherSearch").addEventListener("input", renderAdminTeacherTable);
    document.getElementById("teacherStatusFilter").addEventListener("change", renderAdminTeacherTable);
    tableBody.addEventListener("click", async event => {
        const button = event.target.closest("[data-teacher-status]");
        if (!button) return;
        button.disabled = true;
        try {
            const result = await apiRequest(
                `/api/admin/teachers/${encodeURIComponent(button.dataset.teacherStatus)}/status`,
                {
                    method: "PATCH",
                    headers: { "Content-Type": "application/json" },
                    body: JSON.stringify({ is_active: button.dataset.isActive === "true" })
                }
            );
            showMessage("teacherListMessage", result.message, true);
            await loadAdminTeachers();
            renderAdminTeacherTable();
        } catch (error) {
            showMessage("teacherListMessage", error.message);
            button.disabled = false;
        }
    });
}

/* DASHBOARD */

async function loadDashboard() {
    const message = document.getElementById("dashboardMessage");
    if (!message) return;
    try {
        await loadTeacher();
        const result = await apiRequest("/api/dashboard");
        const data = result.data;
        document.getElementById("studentCount").textContent = data.student_count;
        document.getElementById("classroomCount").textContent = data.classroom_count;
        document.getElementById("subjectCount").textContent = data.subject_count;
        document.getElementById("attendancePercent").textContent = `${data.average_attendance_percent}%`;
        const recent = data.recent_sessions || [];
        const table = document.getElementById("recentSessions");
        if (!recent.length) {
            table.innerHTML = "<tr><td colspan='4'>No attendance sessions yet.</td></tr>";
            return;
        }
        table.innerHTML = recent.map(session => `
            <tr>
                <td>${escapeHTML(session.attendance_date)}</td>
                <td>${escapeHTML(session.classroom_name)}</td>
                <td>${escapeHTML(session.subject_name)}</td>
                <td><span class="badge">${escapeHTML(session.session_status)}</span></td>
            </tr>
        `).join("");
    } catch (error) {
        message.textContent = error.message;
        if (error.status === 401) window.location.href = "/login";
    }
}

/* STUDENTS */

function studentSelectMarkup(students) {
    return students.map(student =>
        `<option value="${student.student_id}">${escapeHTML(student.name)} · ${escapeHTML(student.usn)}</option>`
    ).join("");
}

async function loadStudents() {
    const table = document.getElementById("studentsTable");
    if (!table) return;
    const canManageStudents = Boolean(document.getElementById("studentForm"));
    const columnCount = canManageStudents ? 7 : 6;
    table.innerHTML = `<tr><td colspan='${columnCount}'>Loading...</td></tr>`;
    try {
        const classrooms = await ensureClassrooms();
        fillSelect(
            document.getElementById("studentClassroom"),
            classroomOptions(classrooms),
            item => item.label,
            "Create a classroom first"
        );
        fillSelect(
            document.getElementById("editClassroom"),
            classroomOptions(classrooms),
            item => item.label,
            "Create a classroom first"
        );
        const result = await apiRequest("/api/students");
        cachedStudents = result.data.students || [];
        const options = studentSelectMarkup(cachedStudents) || "<option value=''>No students yet</option>";
        const editStudentId = document.getElementById("editStudentId");
        const photoStudentId = document.getElementById("photoStudentId");
        if (editStudentId) editStudentId.innerHTML = options;
        if (photoStudentId) photoStudentId.innerHTML = options;
        if (!cachedStudents.length) {
            table.innerHTML = `<tr><td colspan='${columnCount}'>No students registered yet.</td></tr>`;
            return;
        }
        table.innerHTML = cachedStudents.map(student => `
            <tr>
                <td>${escapeHTML(student.student_id)}</td>
                <td>${escapeHTML(student.name)}</td>
                <td>${escapeHTML(student.usn)}</td>
                <td>${escapeHTML(student.classroom_name)}${student.section ? " · " + escapeHTML(student.section) : ""}</td>
                <td>${escapeHTML(student.semester || "—")}</td>
                <td>${student.has_embedding ? "Stored" : "Missing"}</td>
                ${canManageStudents ? `<td><button type="button" class="btn btn-secondary btn-small" data-delete="${student.student_id}">Delete</button></td>` : ""}
            </tr>
        `).join("");
        fillEditStudent();
    } catch (error) {
        table.innerHTML = `<tr><td colspan="${columnCount}">${escapeHTML(error.message)}</td></tr>`;
    }
}

function fillEditStudent() {
    const select = document.getElementById("editStudentId");
    if (!select) return;
    const student = cachedStudents.find(item => String(item.student_id) === select.value);
    if (!student) return;
    document.getElementById("editName").value = student.name;
    document.getElementById("editUsn").value = student.usn;
    document.getElementById("editClassroom").value = student.classroom_id;
    document.getElementById("editSemester").value = student.semester || "";
}

const studentForm = document.getElementById("studentForm");
if (studentForm) {
    studentForm.addEventListener("submit", async event => {
        event.preventDefault();
        const button = document.getElementById("studentSubmit");
        button.disabled = true;
        setLoading(true, "Detecting the face and creating a numerical embedding...");
        try {
            const formData = new FormData(studentForm);
            const result = await apiRequest("/api/students", { method: "POST", body: formData });
            showMessage("studentMessage", result.message, true);
            studentForm.reset();
            cachedClassrooms = [];
            await loadStudents();
        } catch (error) {
            showMessage("studentMessage", error.message);
        } finally {
            button.disabled = false;
            setLoading(false);
        }
    });

    document.getElementById("studentsTable").addEventListener("click", async event => {
        const button = event.target.closest("[data-delete]");
        if (!button) return;
        if (!window.confirm("Delete this student and the stored face embedding?")) return;
        try {
            const result = await apiRequest(`/api/students/${button.dataset.delete}`, { method: "DELETE" });
            showMessage("studentMessage", result.message, true);
            await loadStudents();
        } catch (error) {
            showMessage("studentMessage", error.message);
        }
    });

    document.getElementById("editStudentId").addEventListener("change", fillEditStudent);
    document.getElementById("editStudentForm").addEventListener("submit", async event => {
        event.preventDefault();
        const studentId = document.getElementById("editStudentId").value;
        try {
            const result = await apiRequest(`/api/students/${studentId}`, {
                method: "PUT",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({
                    name: document.getElementById("editName").value.trim(),
                    usn: document.getElementById("editUsn").value.trim(),
                    classroom_id: Number(document.getElementById("editClassroom").value),
                    semester: document.getElementById("editSemester").value.trim()
                })
            });
            showMessage("editStudentMessage", result.message, true);
            await loadStudents();
        } catch (error) {
            showMessage("editStudentMessage", error.message);
        }
    });

    document.getElementById("photoForm").addEventListener("submit", async event => {
        event.preventDefault();
        setLoading(true, "Comparing the new photo and replacing the embedding...");
        try {
            const formData = new FormData();
            formData.append("reference_photo", document.getElementById("replacementPhoto").files[0]);
            formData.append("consent", document.getElementById("photoConsent").checked ? "yes" : "");
            const studentId = document.getElementById("photoStudentId").value;
            const result = await apiRequest(`/api/students/${studentId}/photo`, {
                method: "POST",
                body: formData
            });
            showMessage("photoMessage", result.message, true);
            document.getElementById("photoForm").reset();
            await loadStudents();
        } catch (error) {
            showMessage("photoMessage", error.message);
        } finally {
            setLoading(false);
        }
    });
}

if (document.getElementById("studentsTable")) {
    loadTeacher().catch(() => {});
    loadStudents();
}

/* CLASSROOMS */

async function loadClassrooms() {
    const container = document.getElementById("classroomList");
    if (!container) return;
    try {
        await loadTeacher();
        cachedClassrooms = [];
        cachedSubjects = [];
        const classrooms = await ensureClassrooms();
        const subjects = await ensureSubjects();
        const options = classroomOptions(classrooms);
        fillSelect(document.getElementById("selectedClassroomId"), options, item => item.label, "No classrooms yet");

        if (!classrooms.length) {
            container.innerHTML = "<p>No assigned classrooms yet.</p>";
        } else {
            container.innerHTML = classrooms.map(room => `
                <button type="button" class="classroom-card" data-room="${room.classroom_id}">
                    <h3>${escapeHTML(room.classroom_name)}</h3>
                    <p>Section ${escapeHTML(room.section || "—")}</p>
                    <p>${escapeHTML(room.student_count)} students</p>
                </button>
            `).join("");
        }

        const subjectTable = document.getElementById("subjectTable");
        if (!subjects.length) {
            subjectTable.innerHTML = "<tr><td colspan='4'>No subjects linked yet.</td></tr>";
        } else {
            subjectTable.innerHTML = subjects.map(subject => `
                <tr>
                    <td>${escapeHTML(subject.subject_name)}</td>
                    <td>${escapeHTML(subject.subject_code)}</td>
                    <td>${escapeHTML(subject.classroom_name)}</td>
                    <td>${escapeHTML(subject.section || "—")}</td>
                </tr>
            `).join("");
        }
    } catch (error) {
        container.textContent = error.message;
    }
}

const classroomStudentsForm = document.getElementById("classroomStudentsForm");
if (classroomStudentsForm) {
    document.getElementById("classroomList").addEventListener("click", event => {
        const card = event.target.closest("[data-room]");
        if (!card) return;
        document.getElementById("selectedClassroomId").value = card.dataset.room;
        classroomStudentsForm.requestSubmit();
    });

    classroomStudentsForm.addEventListener("submit", async event => {
        event.preventDefault();
        const id = document.getElementById("selectedClassroomId").value;
        const table = document.getElementById("classroomStudentsTable");
        try {
            const result = await apiRequest(`/api/classrooms/${encodeURIComponent(id)}/students`);
            const students = result.data.students || [];
            if (!students.length) {
                table.innerHTML = "<tr><td colspan='4'>No students in this classroom.</td></tr>";
                return;
            }
            table.innerHTML = students.map(student => `
                <tr>
                    <td>${escapeHTML(student.student_id)}</td>
                    <td>${escapeHTML(student.name)}</td>
                    <td>${escapeHTML(student.usn)}</td>
                    <td>${student.has_embedding ? "Stored" : "Missing"}</td>
                </tr>
            `).join("");
            showMessage("classroomMessage", "Students loaded.", true);
        } catch (error) {
            showMessage("classroomMessage", error.message);
        }
    });

    loadClassrooms();
}

/* ATTENDANCE */

let currentSessionId = null;

function matchBadge(match) {
    if (match === "recognized") return "<span class='badge good'>Recognized</span>";
    if (match === "uncertain") return "<span class='badge warn'>Uncertain — left absent</span>";
    return "<span class='badge'>Not seen</span>";
}

function renderReview(data) {
    currentSessionId = data.session.session_id;
    document.getElementById("sessionId").value = currentSessionId;
    renderUnknownFaces(data);
    renderFaceDiagnostics(data);
    const summary = data.summary || {};
    const warning = data.session.error_message
        ? `<p class="message error">${escapeHTML(data.session.error_message)}</p>`
        : "";
    document.getElementById("sessionDetails").innerHTML = `
        ${warning}
        <p>Session ${escapeHTML(data.session.session_id)} · ${escapeHTML(data.session.attendance_date)} · ${escapeHTML(data.session.session_status)}</p>
        <p>${escapeHTML(summary.recognized || 0)} recognized, ${escapeHTML(summary.uncertain || 0)} uncertain, ${escapeHTML(summary.unknown_faces || 0)} unknown faces.</p>
        <p class="muted">Uncertain matches are not marked present. Change a row only if you have reviewed it.</p>
    `;
    const records = data.records || [];
    const container = document.getElementById("confirmationRecords");
    if (!records.length) {
        container.innerHTML = "<p>This classroom has no students to mark.</p>";
        container.dataset.count = "0";
        return;
    }
    container.innerHTML = records.map((record, index) => `
        <div class="record-row">
            <div>
                <strong>${escapeHTML(record.name)}</strong>
                <span class="muted-inline">${escapeHTML(record.usn)}</span>
                ${matchBadge(record.match)}
                ${record.distance !== null && record.distance !== undefined ? `<span class="muted-inline">distance ${escapeHTML(record.distance)}</span>` : ""}
            </div>
            <select name="status_${index}" aria-label="Status for ${escapeHTML(record.name)}">
                <option value="present" ${record.status === "present" ? "selected" : ""}>Present</option>
                <option value="absent" ${record.status === "absent" ? "selected" : ""}>Absent</option>
            </select>
            <input type="hidden" name="student_${index}" value="${escapeHTML(record.student_id)}">
        </div>
    `).join("");
    container.dataset.count = records.length;
}

function renderFaceDiagnostics(data) {
    const container = document.getElementById("faceDiagnostics");
    const counts = data.face_detection_counts;
    if (!counts) {
        container.innerHTML = `
            <h3>Face diagnostics</h3>
            <p class="muted">Diagnostics were not run because this classroom has no enrolled face embeddings, or they are unavailable after reloading a session.</p>
        `;
        return;
    }

    const diagnostics = Array.isArray(data.face_diagnostics) ? data.face_diagnostics : [];
    const rows = diagnostics.map(face => `
        <tr>
            <td>${escapeHTML(face.face_index)}</td>
            <td>${escapeHTML(face.width)} x ${escapeHTML(face.height)} px</td>
            <td>${face.nearest_distance === null ? "Unavailable" : escapeHTML(face.nearest_distance)}</td>
            <td>${escapeHTML(face.outcome)}</td>
        </tr>
    `).join("");
    container.innerHTML = `
        <h3>Face diagnostics</h3>
        <p>DeepFace detections: ${escapeHTML(counts.deepface_detections)};
           zero-confidence rejected: ${escapeHTML(counts.zero_confidence_rejections)};
           under 20 px rejected: ${escapeHTML(counts.undersized_rejections)};
           usable: ${escapeHTML(counts.usable_faces)}.</p>
        ${counts.invalid_face_results || counts.invalid_embedding_rejections
            ? `<p>Invalid face results: ${escapeHTML(counts.invalid_face_results)};
               invalid embeddings: ${escapeHTML(counts.invalid_embedding_rejections)}.</p>`
            : ""}
        ${diagnostics.length ? `
            <div class="table-wrapper">
                <table>
                    <thead><tr><th>Face</th><th>Box size</th><th>Nearest cosine distance</th><th>Outcome</th></tr></thead>
                    <tbody>${rows}</tbody>
                </table>
            </div>
        ` : "<p class='muted'>No usable faces were available for matching.</p>"}
        <p class="muted">Per-face diagnostics are returned with the upload only and are not saved for session reload.</p>
    `;
}

function renderUnknownFaces(data) {
    const section = document.getElementById("unknownFaceReview");
    const container = document.getElementById("unknownFaceList");
    const unknownFaces = Array.isArray(data.unknown_faces) ? data.unknown_faces : [];
    section.hidden = unknownFaces.length === 0;
    if (!unknownFaces.length) {
        container.replaceChildren();
        return;
    }

    container.innerHTML = unknownFaces.map(face => {
        const sourceImage = typeof face.source_image === "string" ? face.source_image : "";
        const facialArea = face.facial_area && typeof face.facial_area === "object"
            ? face.facial_area
            : {};
        const imageMarkup = sourceImage
            ? `<div class="unknown-face-image">
                    <img data-unknown-image
                         src="/api/attendance/${encodeURIComponent(data.session.session_id)}/images/${encodeURIComponent(sourceImage)}"
                         alt="Original uploaded image containing unknown face ${escapeHTML(face.face_index)}"
                         data-face-x="${escapeHTML(facialArea.x ?? "")}"
                         data-face-y="${escapeHTML(facialArea.y ?? "")}"
                         data-face-width="${escapeHTML(facialArea.w ?? "")}"
                         data-face-height="${escapeHTML(facialArea.h ?? "")}">
                    <span class="unknown-face-highlight" data-face-highlight hidden></span>
                </div>
                <p class="unknown-face-fallback" data-image-fallback hidden></p>`
            : `<p class="unknown-face-fallback">Original uploaded image is unavailable.</p>`;
        const distance = face.distance === null || face.distance === undefined
            ? "Unavailable"
            : escapeHTML(face.distance);
        return `<article class="unknown-face-card">
            <h3>Unknown face</h3>
            <p>Face index: ${escapeHTML(face.face_index)}</p>
            <p>Recognition distance: ${distance}</p>
            ${imageMarkup}
        </article>`;
    }).join("");

    container.querySelectorAll("[data-unknown-image]").forEach(image => {
        const highlight = image.parentElement.querySelector("[data-face-highlight]");
        const fallback = image.parentElement.nextElementSibling;
        const showFallback = message => {
            fallback.textContent = message;
            fallback.hidden = false;
        };
        const showImage = () => {
            const rawCoordinates = [
                image.dataset.faceX,
                image.dataset.faceY,
                image.dataset.faceWidth,
                image.dataset.faceHeight
            ];
            const coordinates = rawCoordinates.map(Number);
            const [x, y, width, height] = coordinates;
            if (
                rawCoordinates.some(value => value === "")
                || !coordinates.every(Number.isFinite)
                || width <= 0
                || height <= 0
                || image.naturalWidth <= 0
                || image.naturalHeight <= 0
            ) {
                showFallback("Face-region coordinates are unavailable; the original image is shown without a highlight.");
                return;
            }

            const left = Math.max(0, Math.min(image.naturalWidth, x));
            const top = Math.max(0, Math.min(image.naturalHeight, y));
            const right = Math.max(left, Math.min(image.naturalWidth, x + width));
            const bottom = Math.max(top, Math.min(image.naturalHeight, y + height));
            if (right <= left || bottom <= top) {
                showFallback("Face-region coordinates are unavailable; the original image is shown without a highlight.");
                return;
            }
            highlight.style.left = `${left / image.naturalWidth * 100}%`;
            highlight.style.top = `${top / image.naturalHeight * 100}%`;
            highlight.style.width = `${(right - left) / image.naturalWidth * 100}%`;
            highlight.style.height = `${(bottom - top) / image.naturalHeight * 100}%`;
            highlight.hidden = false;
        };

        image.addEventListener("load", showImage);
        image.addEventListener("error", () => {
            image.hidden = true;
            showFallback("Original uploaded image is unavailable.");
        });
        if (image.complete) {
            if (image.naturalWidth > 0) showImage();
            else if (image.currentSrc) showFallback("Original uploaded image is unavailable.");
        }
    });
}

async function prepareAttendancePage() {
    if (!document.getElementById("attendanceUploadForm")) return;
    try {
        await loadTeacher();
        const classrooms = await ensureClassrooms();
        await ensureSubjects();
        const options = classroomOptions(classrooms);
        ["attendanceClassroom", "recordsClassroom"].forEach(id => {
            fillSelect(document.getElementById(id), options, item => item.label, "Create a classroom first");
        });
        const classroomSelect = document.getElementById("attendanceClassroom");
        const syncSubjects = () => {
            fillSubjectSelect(document.getElementById("attendanceSubject"), classroomSelect.value);
            fillSubjectSelect(document.getElementById("recordsSubject"), document.getElementById("recordsClassroom").value);
        };
        classroomSelect.addEventListener("change", syncSubjects);
        document.getElementById("recordsClassroom").addEventListener("change", syncSubjects);
        syncSubjects();
        document.getElementById("attendanceDate").value = todayISO();
    } catch (error) {
        showMessage("attendanceMessage", error.message);
    }
}

const attendanceUploadForm = document.getElementById("attendanceUploadForm");
if (attendanceUploadForm) {
    attendanceUploadForm.addEventListener("submit", async event => {
        event.preventDefault();
        const button = document.getElementById("uploadButton");
        button.disabled = true;
        setLoading(true, "Detecting faces and comparing numerical embeddings...");
        try {
            const formData = new FormData(attendanceUploadForm);
            const files = document.getElementById("attendanceFiles").files;
            formData.delete("files");
            for (const file of files) formData.append("files[]", file);
            const result = await apiRequest("/api/attendance/upload", { method: "POST", body: formData });
            showMessage("attendanceMessage", result.message, true);
            renderReview(result.data);
        } catch (error) {
            showMessage("attendanceMessage", error.message);
        } finally {
            button.disabled = false;
            setLoading(false);
        }
    });

    document.getElementById("sessionForm").addEventListener("submit", async event => {
        event.preventDefault();
        try {
            const id = document.getElementById("sessionId").value;
            const result = await apiRequest(`/api/attendance/${encodeURIComponent(id)}`);
            renderReview(result.data);
        } catch (error) {
            showMessage("confirmMessage", error.message);
        }
    });

    document.getElementById("confirmForm").addEventListener("submit", async event => {
        event.preventDefault();
        if (!currentSessionId) {
            showMessage("confirmMessage", "Process a photograph or load a session first.");
            return;
        }
        const container = document.getElementById("confirmationRecords");
        const count = Number(container.dataset.count || 0);
        if (!count) {
            showMessage("confirmMessage", "There are no students to confirm.");
            return;
        }
        const records = [];
        for (let index = 0; index < count; index++) {
            records.push({
                student_id: Number(container.querySelector(`[name="student_${index}"]`).value),
                status: container.querySelector(`[name="status_${index}"]`).value
            });
        }
        try {
            const result = await apiRequest(`/api/attendance/${currentSessionId}/confirm`, {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({ records })
            });
            showMessage("confirmMessage", result.message, true);
        } catch (error) {
            showMessage("confirmMessage", error.message);
        }
    });

    document.getElementById("recordsForm").addEventListener("submit", async event => {
        event.preventDefault();
        const params = new URLSearchParams(new FormData(document.getElementById("recordsForm")));
        const container = document.getElementById("attendanceRecords");
        try {
            const result = await apiRequest(`/api/attendance/records?${params}`);
            const records = result.data.records || [];
            if (!records.length) {
                container.textContent = "No confirmed attendance for that class, subject and date.";
                return;
            }
            container.innerHTML = `
                <div class="table-wrapper">
                    <table>
                        <thead><tr><th>Student</th><th>USN</th><th>Edit status</th><th>Date</th><th></th></tr></thead>
                        <tbody>
                            ${records.map(record => `
                                <tr>
                                    <td>${escapeHTML(record.name)}</td>
                                    <td>${escapeHTML(record.usn)}</td>
                                    <td>
                                        <select data-edit-status="${record.student_id}" aria-label="Edit status for ${escapeHTML(record.name)}">
                                            <option value="present" ${record.status === "present" ? "selected" : ""}>Present</option>
                                            <option value="absent" ${record.status === "absent" ? "selected" : ""}>Absent</option>
                                        </select>
                                    </td>
                                    <td>${escapeHTML(record.attendance_date)}</td>
                                    <td><button type="button" class="btn btn-secondary btn-small" data-save-record="${record.student_id}" data-subject="${record.subject_id}" data-date="${record.attendance_date}">Save status</button></td>
                                </tr>
                            `).join("")}
                        </tbody>
                    </table>
                </div>
            `;
        } catch (error) {
            container.textContent = error.message;
        }
    });

    document.getElementById("attendanceRecords").addEventListener("click", async event => {
        const button = event.target.closest("[data-save-record]");
        if (!button) return;
        const row = button.closest("tr");
        const status = row.querySelector("[data-edit-status]").value;
        try {
            const result = await apiRequest("/api/attendance/records", {
                method: "PUT",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({
                    student_id: Number(button.dataset.saveRecord),
                    subject_id: Number(button.dataset.subject),
                    attendance_date: button.dataset.date,
                    status
                })
            });
            showMessage("recordsMessage", result.message, true);
        } catch (error) {
            showMessage("recordsMessage", error.message);
        }
    });

    prepareAttendancePage();
}

/* ADMINISTRATOR REPORTS */

async function prepareAdminReports() {
    const form = document.getElementById("adminReportForm");
    if (!form) return;
    try {
        const [teacherResult, classroomResult, subjectResult] = await Promise.all([
            apiRequest("/api/admin/teachers"),
            apiRequest("/api/classrooms"),
            apiRequest("/api/subjects")
        ]);
        const teacherSelect = document.getElementById("adminReportTeacher");
        teacherSelect.innerHTML = '<option value="">All assigned teachers</option>' + (teacherResult.data.teachers || []).map(teacher =>
            `<option value="${teacher.teacher_id}">${escapeHTML(teacher.name)} — ${escapeHTML(teacher.email)}</option>`
        ).join("");
        fillSelect(
            document.getElementById("adminReportClassroom"),
            classroomOptions(classroomResult.data.classrooms || []),
            item => item.label,
            "No classrooms"
        );
        fillSelect(
            document.getElementById("adminReportSubject"),
            (subjectResult.data.subjects || []).map(subject => ({
                value: subject.subject_id,
                label: `${subject.subject_name} (${subject.subject_code})`
            })),
            item => item.label,
            "No subjects"
        );
        renderAdminReportEmpty();
    } catch (error) {
        showMessage("adminReportMessage", error.message);
    }

    form.addEventListener("submit", async event => {
        event.preventDefault();
        const params = new URLSearchParams(new FormData(form));
        try {
            const result = await apiRequest(`/api/reports?${params}`);
            renderAdminReport(result.data);
            showMessage("adminReportMessage", result.message, true);
        } catch (error) {
            showMessage("adminReportMessage", error.message);
        }
    });

    document.getElementById("adminExportReport").addEventListener("click", async () => {
        const params = new URLSearchParams(new FormData(form));
        try {
            const response = await fetch(`/api/reports/export?${params}`, { credentials: "same-origin" });
            const contentType = response.headers.get("content-type") || "";
            if (!response.ok || contentType.includes("application/json")) {
                const result = await response.json();
                throw new Error(result.message || "Export failed.");
            }
            const blob = await response.blob();
            const link = document.createElement("a");
            link.href = URL.createObjectURL(blob);
            link.download = "attendance-report.csv";
            link.click();
            URL.revokeObjectURL(link.href);
            showMessage("adminReportMessage", "CSV downloaded.", true);
        } catch (error) {
            showMessage("adminReportMessage", error.message);
        }
    });
}

function renderAdminReportEmpty() {
    document.getElementById("adminReportMeta").textContent = "";
    document.getElementById("adminReportChart").innerHTML = "";
    document.getElementById("adminReportTable").innerHTML =
        "<tr><td colspan='6'>Choose filters and generate a report.</td></tr>";
}

function renderAdminReport(data) {
    document.getElementById("adminReportMeta").textContent =
        `${data.classes_conducted} confirmed class${data.classes_conducted === 1 ? "" : "es"} from ${data.from_date} to ${data.to_date}.`;
    const students = data.students || [];
    if (!students.length) {
        document.getElementById("adminReportChart").innerHTML = "";
        document.getElementById("adminReportTable").innerHTML =
            "<tr><td colspan='6'>No students in this classroom.</td></tr>";
        return;
    }
    document.getElementById("adminReportChart").innerHTML = students.map(student => `
        <div class="chart-row">
            <span>${escapeHTML(student.name)}</span>
            <div class="bar"><span style="width:${Math.max(0, Math.min(100, student.attendance_percent))}%"></span></div>
            <strong>${escapeHTML(student.attendance_percent)}%</strong>
        </div>
    `).join("");
    document.getElementById("adminReportTable").innerHTML = students.map(student => `
        <tr>
            <td>${escapeHTML(student.name)}</td>
            <td>${escapeHTML(student.usn)}</td>
            <td>${escapeHTML(student.classes_conducted)}</td>
            <td>${escapeHTML(student.classes_attended)}</td>
            <td>${escapeHTML(student.classes_absent)}</td>
            <td>${escapeHTML(student.attendance_percent)}%</td>
        </tr>
    `).join("");
}

/* REPORTS */

async function prepareReports() {
    if (!document.getElementById("reportForm")) return;
    try {
        await loadTeacher();
        const classrooms = await ensureClassrooms();
        await ensureSubjects();
        fillSelect(
            document.getElementById("reportClassroom"),
            classroomOptions(classrooms),
            item => item.label,
            "Create a classroom first"
        );
        const sync = () => fillSubjectSelect(
            document.getElementById("reportSubject"),
            document.getElementById("reportClassroom").value
        );
        document.getElementById("reportClassroom").addEventListener("change", sync);
        sync();
    } catch (error) {
        showMessage("reportMessage", error.message);
    }
}

function renderReport(data) {
    document.getElementById("reportMeta").textContent =
        `${data.classes_conducted} confirmed class${data.classes_conducted === 1 ? "" : "es"} from ${data.from_date} to ${data.to_date}.`;
    const students = data.students || [];
    const chart = document.getElementById("reportChart");
    const table = document.getElementById("reportTable");
    if (!students.length) {
        chart.innerHTML = "";
        table.innerHTML = "<tr><td colspan='6'>No students in this classroom.</td></tr>";
        return;
    }
    chart.innerHTML = students.map(student => `
        <div class="chart-row">
            <span>${escapeHTML(student.name)}</span>
            <div class="bar"><span style="width:${Math.max(0, Math.min(100, student.attendance_percent))}%"></span></div>
            <strong>${escapeHTML(student.attendance_percent)}%</strong>
        </div>
    `).join("");
    table.innerHTML = students.map(student => `
        <tr>
            <td>${escapeHTML(student.name)}</td>
            <td>${escapeHTML(student.usn)}</td>
            <td>${escapeHTML(student.classes_conducted)}</td>
            <td>${escapeHTML(student.classes_attended)}</td>
            <td>${escapeHTML(student.classes_absent)}</td>
            <td>${escapeHTML(student.attendance_percent)}%</td>
        </tr>
    `).join("");
}

const reportForm = document.getElementById("reportForm");
if (reportForm) {
    reportForm.addEventListener("submit", async event => {
        event.preventDefault();
        const params = new URLSearchParams(new FormData(reportForm));
        try {
            const result = await apiRequest(`/api/reports?${params}`);
            renderReport(result.data);
            showMessage("reportMessage", result.message, true);
        } catch (error) {
            showMessage("reportMessage", error.message);
        }
    });

    document.getElementById("exportReport").addEventListener("click", async () => {
        const params = new URLSearchParams(new FormData(reportForm));
        try {
            const response = await fetch(`/api/reports/export?${params}`, { credentials: "same-origin" });
            const contentType = response.headers.get("content-type") || "";
            if (!response.ok || contentType.includes("application/json")) {
                const result = await response.json();
                throw new Error(result.message || "Export failed.");
            }
            const blob = await response.blob();
            const link = document.createElement("a");
            link.href = URL.createObjectURL(blob);
            link.download = "attendance-report.csv";
            link.click();
            URL.revokeObjectURL(link.href);
            showMessage("reportMessage", "CSV downloaded.", true);
        } catch (error) {
            showMessage("reportMessage", error.message);
        }
    });

    prepareReports();
}

prepareAdminDashboard();
prepareAdminTeachers();
prepareAdminStudents();
prepareAdminClassrooms();
prepareAdminSubjects();
bindAdminAssignmentEvents();
loadAdminAssignments();
prepareAdminReports();
loadDashboard();
