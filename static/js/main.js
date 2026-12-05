/* ExamShield India - Shared Frontend JavaScript Helpers */

function addQuestionBlock(containerId, includeMarks) {
    const container = document.getElementById(containerId);
    if (!container) return;
    const count = container.querySelectorAll(".question-block").length + 1;
    const div = document.createElement("div");
    div.className = "question-block";
    const marksHtml = includeMarks ? `
        <div class="form-group">
            <label>Marks for this question</label>
            <input type="number" name="question_marks[]" class="form-control" value="1" min="1">
        </div>` : "";
    div.innerHTML = `
        <div class="question-block-header">
            <strong>Question ${count}</strong>
            <button type="button" class="btn btn-secondary btn-sm" onclick="this.closest('.question-block').remove()">Remove</button>
        </div>
        <div class="form-group">
            <label>Question Text</label>
            <input type="text" name="question_text[]" class="form-control" placeholder="Enter question here" required>
        </div>
        <div class="form-row">
            <div class="form-group"><label>Option A</label><input type="text" name="option_a[]" class="form-control" required></div>
            <div class="form-group"><label>Option B</label><input type="text" name="option_b[]" class="form-control" required></div>
            <div class="form-group"><label>Option C</label><input type="text" name="option_c[]" class="form-control" required></div>
            <div class="form-group"><label>Option D</label><input type="text" name="option_d[]" class="form-control" required></div>
        </div>
        <div class="form-row">
            <div class="form-group">
                <label>Correct Answer</label>
                <select name="correct_option[]" class="form-control">
                    <option value="A">Option A</option>
                    <option value="B">Option B</option>
                    <option value="C">Option C</option>
                    <option value="D">Option D</option>
                </select>
            </div>
            ${marksHtml}
        </div>`;
    container.appendChild(div);
}

function toggleAssignmentMode() {
    const mode = document.querySelector('input[name="assignment_mode"]:checked');
    const list = document.getElementById("studentAssignmentList");
    const photoHint = document.getElementById("photosOnlyHint");
    if (!mode) return;
    const isAssigned = mode.value === "assigned" || mode.value === "specific";
    if (list) list.classList.toggle("hidden", !isAssigned);
    if (photoHint) photoHint.classList.toggle("hidden", mode.value !== "photos_only");
}

function filterStudentCheckboxes(query) {
    const q = (query || "").toLowerCase().trim();
    document.querySelectorAll("#studentAssignmentList .checkbox-list label").forEach(function(lbl) {
        lbl.style.display = lbl.textContent.toLowerCase().includes(q) ? "flex" : "none";
    });
}

function setAllStudentCheckboxes(checked) {
    document.querySelectorAll('#studentAssignmentList input[name="assigned_students"]').forEach(function(cb) {
        if (cb.closest("label").style.display !== "none") {
            cb.checked = checked;
        }
    });
}

document.addEventListener("DOMContentLoaded", function() {
    const navBtn = document.getElementById("navToggleBtn");
    const navLinks = document.getElementById("navbarLinks");
    if (navBtn && navLinks) {
        navBtn.addEventListener("click", function() {
            const isOpen = navLinks.classList.toggle("is-open");
            navBtn.setAttribute("aria-expanded", isOpen ? "true" : "false");
        });
    }

    const sidebarToggle = document.getElementById("sidebarToggleBtn");
    const sidebar = document.getElementById("appSidebar");
    const backdrop = document.getElementById("sidebarBackdrop");
    if (sidebarToggle && sidebar) {
        sidebarToggle.addEventListener("click", function() {
            sidebar.classList.toggle("is-open");
            if (backdrop) backdrop.classList.toggle("is-open");
        });
    }
    if (backdrop && sidebar) {
        backdrop.addEventListener("click", function() {
            sidebar.classList.remove("is-open");
            backdrop.classList.remove("is-open");
        });
    }

    document.querySelectorAll("[data-toggle-password]").forEach(function(btn) {
        btn.addEventListener("click", function() {
            const input = document.getElementById(btn.getAttribute("data-toggle-password"));
            if (!input) return;
            const show = input.type === "password";
            input.type = show ? "text" : "password";
            btn.textContent = show ? "Hide" : "Show";
        });
    });
});
