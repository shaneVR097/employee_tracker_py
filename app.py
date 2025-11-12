import os
import secrets
import re
from datetime import datetime, timedelta
from flask import Flask, render_template, request, redirect, url_for, flash, jsonify, Response
from flask_sqlalchemy import SQLAlchemy
from flask_login import LoginManager, UserMixin, login_user, logout_user, login_required, current_user
from flask_bcrypt import Bcrypt
from haversine import haversine, haversine_vector, Unit, inverse_haversine, Direction
from sqlalchemy import func
import io
import csv
import random
import time
import threading

app = Flask(__name__)
app.config['SECRET_KEY'] = 'a-very-secret-and-secure-key-for-phase-7-final-live'
basedir = os.path.abspath(os.path.dirname(__file__))
app.config['SQLALCHEMY_DATABASE_URI'] = 'sqlite:///' + os.path.join(basedir, 'database.db')
app.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False

db = SQLAlchemy(app)
bcrypt = Bcrypt(app)
login_manager = LoginManager(app)
login_manager.login_view = 'login'
login_manager.login_message_category = 'info'

online_users = {}

# --- Mock Movement Simulation ---
simulation_thread = None
simulation_active = False
SIMULATED_USER_ID = None # Will be set to the first available employee
SECTOR_V_KOLKATA = (22.5726, 88.4339) 

def is_password_strong(password):
    if len(password) < 8: return False, "Password must be at least 8 characters long."
    if not re.search(r"[A-Z]", password): return False, "Password must contain an uppercase letter."
    if not re.search(r"[a-z]", password): return False, "Password must contain a lowercase letter."
    if not re.search(r"\d", password): return False, "Password must contain a number."
    if not re.search(r"[!@#$%^&*(),.?\":{}|<>]", password): return False, "Password must contain a special character."
    return True, "Password is strong."

@login_manager.user_loader
def load_user(user_id):
    return User.query.get(int(user_id))

class ActionLog(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    timestamp = db.Column(db.DateTime, default=datetime.utcnow)
    action = db.Column(db.String(255), nullable=False)
    user = db.relationship('User', foreign_keys=[user_id])

class Alert(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    alert_type = db.Column(db.String(50), nullable=False)
    timestamp = db.Column(db.DateTime, default=datetime.utcnow)
    lat = db.Column(db.Float)
    lon = db.Column(db.Float)
    admin_acknowledged = db.Column(db.Boolean, default=False)
    message = db.Column(db.String(255))

class Location(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    timestamp = db.Column(db.DateTime, default=datetime.utcnow)
    lat = db.Column(db.Float, nullable=False)
    lon = db.Column(db.Float, nullable=False)
    accuracy = db.Column(db.Float)
    status = db.Column(db.String(20), nullable=False)

class Group(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(100), unique=True, nullable=False)
    location_address = db.Column(db.String(255))
    location_lat = db.Column(db.Float)
    location_lon = db.Column(db.Float)
    radius = db.Column(db.Float, nullable=False)
    warning_radius = db.Column(db.Float, nullable=False)
    owner_admin_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    owner = db.relationship('User', foreign_keys=[owner_admin_id], backref='owned_groups')

class User(db.Model, UserMixin):
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(100), nullable=False)
    email = db.Column(db.String(120), unique=True, nullable=False)
    phone = db.Column(db.String(20), nullable=True)
    password_hash = db.Column(db.String(128), nullable=False)
    role = db.Column(db.String(50), nullable=False)
    department = db.Column(db.String(100))
    emp_id = db.Column(db.String(50), unique=True, nullable=True)
    status = db.Column(db.String(20), default='Inactive')
    is_setup_complete = db.Column(db.Boolean, default=False)
    invite_token = db.Column(db.String(32), unique=True, nullable=True)
    created_by_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=True)
    creator = db.relationship('User', foreign_keys=[created_by_id], remote_side=[id], backref='created_users')
    group_id = db.Column(db.Integer, db.ForeignKey('group.id'), nullable=True)
    group = db.relationship('Group', foreign_keys=[group_id], backref='members')
    locations = db.relationship('Location', backref='user', lazy=True, cascade="all, delete-orphan")
    alerts = db.relationship('Alert', backref='user', lazy=True, cascade="all, delete-orphan")
    action_logs = db.relationship('ActionLog', foreign_keys=[ActionLog.user_id], cascade="all, delete-orphan")
    is_flagged = db.Column(db.Boolean, default=False)
    tracking_enabled = db.Column(db.Boolean, default=True)

    def set_password(self, password):
        self.password_hash = bcrypt.generate_password_hash(password).decode('utf-8')
    def check_password(self, password):
        return bcrypt.check_password_hash(self.password_hash, password)

def log_action(user, action_str):
    log = ActionLog(user_id=user.id, action=action_str)
    db.session.add(log)

def mock_movement_simulator():
    global simulation_active, SIMULATED_USER_ID
    with app.app_context():
        if not SIMULATED_USER_ID:
            first_employee = User.query.filter_by(role='Employee').first()
            if not first_employee:
                print("SIMULATION: No employees found to simulate.")
                simulation_active = False
                return
            SIMULATED_USER_ID = first_employee.id

        employee = User.query.get(SIMULATED_USER_ID)
        if not employee or not employee.group:
            print(f"SIMULATION: Employee {employee.name} not in a group. Stopping.")
            simulation_active = False
            return
        
        group_center = (employee.group.location_lat, employee.group.location_lon)
        current_pos = group_center
        direction = random.choice(list(Direction))

        print(f"SIMULATION: Starting for {employee.name} in group {employee.group.name}. Center: {group_center}")

        while simulation_active:
            distance_to_move = random.uniform(20, 50) # meters
            current_pos = inverse_haversine(current_pos, distance_to_move, direction)
            
            distance_from_center = haversine(group_center, current_pos, unit=Unit.METERS)

            if distance_from_center > employee.group.radius * 1.2:
                direction = haversine_vector(current_pos, group_center)[1] # Turn back towards center

            last_loc = Location.query.filter_by(user_id=employee.id).order_by(Location.timestamp.desc()).first()
            prev_status = last_loc.status if last_loc else "unknown"
            
            new_status = "ungrouped"
            if distance_from_center <= employee.group.warning_radius: new_status = "inside"
            elif distance_from_center <= employee.group.radius: new_status = "warning"
            else: new_status = "outside"

            if new_status == "warning" and prev_status == "inside":
                db.session.add(Alert(user_id=employee.id, alert_type="Warning", lat=current_pos[0], lon=current_pos[1]))
            elif new_status == "outside" and prev_status != "outside":
                db.session.add(Alert(user_id=employee.id, alert_type="Breach", lat=current_pos[0], lon=current_pos[1]))
            elif new_status == "inside" and prev_status != "inside":
                db.session.add(Alert(user_id=employee.id, alert_type="SafeReturn", lat=current_pos[0], lon=current_pos[1]))

            new_location = Location(user_id=employee.id, lat=current_pos[0], lon=current_pos[1], accuracy=10, status=new_status)
            db.session.add(new_location)
            db.session.commit()
            
            time.sleep(random.randint(5, 10))
    print("SIMULATION: Thread finished.")

@app.before_request
def before_request_callback():
    if current_user.is_authenticated:
        online_users[current_user.id] = datetime.utcnow()

@app.cli.command("init-db")
def init_db_command():
    db.create_all()
    if not User.query.filter_by(role='Super Admin').first():
        super_admin = User(name='Default Super Admin', email='superadmin@email.com', role='Super Admin', status='Active')
        super_admin.set_password('123456')
        db.session.add(super_admin)
        db.session.commit()
    print("Database initialized/updated!")

@app.route('/', methods=['GET', 'POST'])
@app.route('/login', methods=['GET', 'POST'])
def login():
    if current_user.is_authenticated:
        if current_user.role == 'Employee': return redirect(url_for('track_me'))
        return redirect(url_for('dashboard'))
    if request.method == 'POST':
        user = User.query.filter_by(email=request.form.get('email')).first()
        if user and user.status == 'Active' and user.check_password(request.form.get('password')):
            login_user(user)
            online_users[user.id] = datetime.utcnow()
            log_action(user, "User logged in.")
            db.session.commit()
            flash('Logged in successfully.', 'success')
            if not user.is_setup_complete: return redirect(url_for('setup'))
            if user.role == 'Employee': return redirect(url_for('track_me'))
            return redirect(url_for('dashboard'))
        else:
            flash('Login failed. Check credentials or account status.', 'danger')
    return render_template('login.html')

@app.route('/setup', methods=['GET', 'POST'])
@login_required
def setup():
    if current_user.is_setup_complete: return redirect(url_for('dashboard'))
    if request.method == 'POST':
        user, user.name, new_password = current_user, request.form.get('name'), request.form.get('password')
        is_strong, message = is_password_strong(new_password)
        if not is_strong:
            flash(message, 'danger'); return render_template('setup.html')
        user.set_password(new_password)
        user.is_setup_complete = True
        log_action(user, "Completed initial account setup.")
        db.session.commit()
        flash('Account setup complete! Welcome.', 'success')
        return redirect(url_for('dashboard'))
    return render_template('setup.html')

@app.route('/logout')
@login_required
def logout():
    log_action(current_user, "User logged out.")
    db.session.commit()
    online_users.pop(current_user.id, None)
    logout_user()
    flash('You have been logged out.', 'info')
    return redirect(url_for('login'))

@app.route('/activate/<token>', methods=['GET', 'POST'])
def activate_account(token):
    user = User.query.filter_by(invite_token=token, status='Inactive').first()
    if not user:
        flash('This invitation link is invalid or has already been used.', 'danger'); return redirect(url_for('login'))
    if request.method == 'POST':
        password = request.form.get('password')
        is_strong, message = is_password_strong(password)
        if not is_strong:
            flash(message, 'danger'); return render_template('activate.html', user=user)
        user.set_password(password)
        user.status, user.is_setup_complete, user.invite_token = 'Active', True, None
        log_action(user, "Activated account via invite link.")
        db.session.commit()
        flash('Your account has been activated! You may now log in.', 'success')
        return redirect(url_for('login'))
    return render_template('activate.html', user=user)

@app.route('/profile', methods=['GET', 'POST'])
@login_required
def profile():
    if request.method == 'POST':
        user = current_user
        user.name, user.phone = request.form.get('name'), request.form.get('phone')
        current_password, new_password, confirm_password = request.form.get('current_password'), request.form.get('new_password'), request.form.get('confirm_password')
        if new_password:
            if not user.check_password(current_password):
                flash('Your current password is incorrect. Please try again.', 'danger'); return render_template('profile.html')
            if new_password != confirm_password:
                flash('New passwords do not match.', 'danger'); return render_template('profile.html')
            is_strong, message = is_password_strong(new_password)
            if not is_strong:
                flash(message, 'danger'); return render_template('profile.html')
            user.set_password(new_password)
            log_action(user, "Updated their own password.")
            flash('Your password has been updated successfully.', 'success')
        log_action(user, "Updated their own profile information.")
        db.session.commit()
        flash('Your profile has been updated.', 'success')
        if user.role == "Employee": return redirect(url_for('track_me'))
        return redirect(url_for('dashboard'))
    return render_template('profile.html')

@app.route('/track')
@login_required
def track_me():
    if current_user.role != 'Employee':
        flash('Only employees can access the tracking page.', 'warning')
        return redirect(url_for('dashboard'))
    return render_template('track.html')

@app.route('/dashboard')
@login_required
def dashboard():
    if current_user.role == 'Employee': return redirect(url_for('track_me'))
    if not current_user.is_setup_complete: return redirect(url_for('setup'))
    
    search_term = request.args.get('search', '').strip()
    
    summary = {}
    if current_user.role == 'Super Admin':
        user_query, group_query = User.query.filter_by(role='Admin'), Group.query
        summary['total_employees'] = User.query.filter_by(role='Employee').count()
        summary['active_employees'] = User.query.filter_by(role='Employee', status='Active').count()
        summary['total_groups'] = Group.query.count()
        summary['active_alerts'] = Alert.query.filter_by(admin_acknowledged=False).count()
    elif current_user.role == 'Admin':
        user_query = User.query.filter_by(role='Employee', created_by_id=current_user.id)
        group_query = Group.query.filter_by(owner_admin_id=current_user.id)
        summary['total_employees'] = user_query.count()
        summary['active_employees'] = user_query.filter_by(status='Active').count()
        summary['total_groups'] = group_query.count()
        employee_ids = [u.id for u in user_query.all()]
        summary['active_alerts'] = Alert.query.filter(Alert.user_id.in_(employee_ids), Alert.admin_acknowledged==False).count()

    if search_term: user_query = user_query.filter(User.name.ilike(f'%{search_term}%'))
    
    managed_users = user_query.order_by(User.name).all()
    if current_user.role == 'Super Admin':
        for admin in managed_users:
            admin.managed_employee_count = User.query.filter_by(created_by_id=admin.id).count()

    managed_groups = group_query.order_by(Group.name).all()
    
    return render_template('dashboard.html', managed_users=managed_users, managed_groups=managed_groups, search_term=search_term, summary=summary, simulation_active=simulation_active)

@app.route('/users/export')
@login_required
def export_users():
    if current_user.role not in ['Super Admin', 'Admin']: return redirect(url_for('dashboard'))
    if current_user.role == 'Super Admin':
        users_to_export = User.query.filter(User.role.in_(['Admin', 'Employee'])).all()
    else:
        users_to_export = User.query.filter_by(created_by_id=current_user.id).all()
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(['ID', 'Name', 'Email', 'Role', 'Department', 'Status', 'Group'])
    for user in users_to_export:
        writer.writerow([user.emp_id or user.id, user.name, user.email, user.role, user.department, user.status, user.group.name if user.group else 'N/A'])
    output.seek(0)
    return Response(output, mimetype="text/csv", headers={"Content-Disposition":"attachment;filename=users_export.csv"})

@app.route('/logs')
@login_required
def action_logs():
    if current_user.role != 'Super Admin':
        flash("Permission denied.", "danger"); return redirect(url_for('dashboard'))
    logs = ActionLog.query.order_by(ActionLog.timestamp.desc()).limit(200).all()
    return render_template('action_logs.html', logs=logs)

@app.route('/create_user', methods=['POST'])
@login_required
def create_user():
    email = request.form.get('email')
    if User.query.filter_by(email=email).first():
        flash('A user with this email already exists.', 'danger'); return redirect(url_for('dashboard'))
    role_to_create = 'Admin' if current_user.role == 'Super Admin' else 'Employee'
    new_user = User( name=request.form.get('name'), email=email, phone=request.form.get('phone'), role=role_to_create, department=request.form.get('department'), emp_id=request.form.get('emp_id') if role_to_create == 'Employee' else None, invite_token=secrets.token_hex(16), created_by_id=current_user.id )
    new_user.set_password(secrets.token_urlsafe(16))
    db.session.add(new_user)
    log_action(current_user, f"Created new user: {new_user.name} ({new_user.email}) with role {role_to_create}.")
    db.session.commit()
    invite_link = url_for('activate_account', token=new_user.invite_token, _external=True)
    flash(f"{role_to_create} '{new_user.name}' created. Invite Link: {invite_link}", 'success')
    return redirect(url_for('dashboard'))

@app.route('/edit_user/<int:user_id>', methods=['GET', 'POST'])
@login_required
def edit_user(user_id):
    user_to_edit = User.query.get_or_404(user_id)
    if (current_user.role == 'Admin' and user_to_edit.created_by_id != current_user.id) or (current_user.role == 'Employee'):
        flash('You do not have permission to edit this user.', 'danger'); return redirect(url_for('dashboard'))
    if request.method == 'POST':
        user_to_edit.email, user_to_edit.phone, user_to_edit.department, user_to_edit.status = request.form.get('email'), request.form.get('phone'), request.form.get('department'), request.form.get('status')
        if current_user.role == 'Super Admin': 
            user_to_edit.role = request.form.get('role')
            if user_to_edit.role == 'Employee':
                new_admin_id = request.form.get('created_by_id')
                if new_admin_id: user_to_edit.created_by_id = new_admin_id
        log_action(current_user, f"Edited user: {user_to_edit.name} ({user_to_edit.id}).")
        db.session.commit()
        flash(f"User '{user_to_edit.name}' has been updated.", 'success')
        return redirect(url_for('dashboard'))
    admins = User.query.filter_by(role='Admin').all() if current_user.role == 'Super Admin' else None
    return render_template('edit_user.html', user=user_to_edit, admins=admins)

@app.route('/delete_user/<int:user_id>', methods=['POST'])
@login_required
def delete_user(user_id):
    user_to_delete = User.query.get_or_404(user_id)
    if (current_user.role == 'Admin' and user_to_delete.created_by_id != current_user.id) or (current_user.role == 'Employee'):
        flash('You do not have permission to delete this user.', 'danger'); return redirect(url_for('dashboard'))
    log_action(current_user, f"Deleted user: {user_to_delete.name} ({user_to_delete.email}).")
    flash(f"User '{user_to_delete.name}' has been deleted.", 'success')
    db.session.delete(user_to_delete)
    db.session.commit()
    return redirect(url_for('dashboard'))

@app.route('/create_group', methods=['GET', 'POST'])
@login_required
def create_group():
    if current_user.role not in ['Super Admin', 'Admin']:
        flash('You do not have permission.', 'danger'); return redirect(url_for('dashboard'))
    if request.method == 'POST':
        owner_id = request.form.get('owner_admin_id') if current_user.role == 'Super Admin' else current_user.id
        new_group = Group( name=request.form.get('name'), location_address=request.form.get('location_address'), location_lat=float(request.form.get('location_lat')), location_lon=float(request.form.get('location_lon')), radius=float(request.form.get('radius')), warning_radius=float(request.form.get('warning_radius')), owner_admin_id=owner_id )
        db.session.add(new_group)
        for emp_id in request.form.getlist('employee_ids'):
            User.query.get(emp_id).group = new_group
        log_action(current_user, f"Created new group: {new_group.name}.")
        db.session.commit()
        flash(f"Group '{new_group.name}' created successfully.", 'success')
        return redirect(url_for('dashboard'))
    admins = User.query.filter_by(role='Admin').all()
    available_employees = User.query.filter_by(role='Employee', group_id=None).all()
    return render_template('create_group.html', available_employees=available_employees, admins=admins)

@app.route('/group/<int:group_id>')
@login_required
def group_detail(group_id):
    group = Group.query.get_or_404(group_id)
    if current_user.role == 'Admin' and group.owner_admin_id != current_user.id:
        flash('You do not have permission to view this group.', 'danger'); return redirect(url_for('dashboard'))
    available_employees = User.query.filter_by(role='Employee', group_id=None).all()
    all_groups = Group.query.filter(Group.id != group_id).all()
    admins = User.query.filter_by(role='Admin').all()
    return render_template('group_detail.html', group=group, available_employees=available_employees, all_groups=all_groups, admins=admins)

@app.route('/group/<int:group_id>/edit', methods=['POST'])
@login_required
def edit_group(group_id):
    group = Group.query.get_or_404(group_id)
    if current_user.role == 'Admin' and group.owner_admin_id != current_user.id:
        flash('You do not have permission to edit this group.', 'danger'); return redirect(url_for('dashboard'))
    group.name, group.location_address = request.form.get('name'), request.form.get('location_address')
    group.location_lat, group.location_lon = float(request.form.get('location_lat')), float(request.form.get('location_lon'))
    group.radius, group.warning_radius = float(request.form.get('radius')), float(request.form.get('warning_radius'))
    if current_user.role == 'Super Admin':
        group.owner_admin_id = request.form.get('owner_admin_id')
    log_action(current_user, f"Edited group: {group.name}.")
    db.session.commit()
    flash('Group details updated successfully.', 'success')
    return redirect(url_for('group_detail', group_id=group_id))

@app.route('/group/<int:group_id>/manage_members', methods=['POST'])
@login_required
def manage_group_members(group_id):
    group = Group.query.get_or_404(group_id)
    if current_user.role == 'Admin' and group.owner_admin_id != current_user.id:
        flash('Permission denied.', 'danger'); return redirect(url_for('dashboard'))
    action = request.form.get('action')
    if action == 'add':
        ids = request.form.getlist('employee_ids_to_add')
        for emp_id in ids: User.query.get(emp_id).group_id = group_id
        log_action(current_user, f"Added {len(ids)} members to group {group.name}.")
        flash(f"{len(ids)} employee(s) added.", 'success')
    elif action == 'remove':
        employee = User.query.get(request.form.get('employee_id_to_remove')); employee.group_id = None
        log_action(current_user, f"Removed {employee.name} from group {group.name}.")
        flash(f"Employee '{employee.name}' removed.", 'success')
    elif action == 'transfer':
        employee = User.query.get(request.form.get('employee_id_to_transfer')); employee.group_id = request.form.get('target_group_id')
        log_action(current_user, f"Transferred {employee.name} to a new group.")
        flash(f"Employee '{employee.name}' transferred.", 'success')
    db.session.commit()
    return redirect(url_for('group_detail', group_id=group_id))

@app.route('/group/<int:group_id>/delete', methods=['POST'])
@login_required
def delete_group(group_id):
    group = Group.query.get_or_404(group_id)
    if current_user.role == 'Admin' and group.owner_admin_id != current_user.id:
        flash('Permission denied.', 'danger'); return redirect(url_for('dashboard'))
    for member in group.members: member.group_id = None
    log_action(current_user, f"Deleted group: {group.name}.")
    db.session.delete(group)
    db.session.commit()
    flash(f"Group '{group.name}' has been deleted.", 'success')
    return redirect(url_for('dashboard'))
    
@app.route('/user/<int:user_id>/toggle_tracking', methods=['POST'])
@login_required
def toggle_tracking(user_id):
    user = User.query.get_or_404(user_id)
    user.tracking_enabled = not user.tracking_enabled
    status = "enabled" if user.tracking_enabled else "disabled"
    log_action(current_user, f"Set tracking for {user.name} to {status}.")
    db.session.commit()
    flash(f"Tracking for {user.name} has been {status}.", 'info')
    return redirect(url_for('dashboard'))

@app.route('/user/<int:user_id>/flag', methods=['POST'])
@login_required
def flag_user(user_id):
    user = User.query.get_or_404(user_id)
    user.is_flagged = not user.is_flagged
    status = "flagged" if user.is_flagged else "unflagged"
    log_action(current_user, f"{status.capitalize()} user: {user.name}.")
    db.session.commit()
    flash(f"{user.name} has been {status}.", 'info')
    return redirect(url_for('dashboard'))

@app.route('/reports', methods=['GET'])
@login_required
def reports():
    if current_user.role not in ['Super Admin', 'Admin']:
        flash('Permission denied.', 'danger'); return redirect(url_for('dashboard'))
    user_id, group_id, start_date_str, end_date_str = request.args.get('user_id', type=int), request.args.get('group_id', type=int), request.args.get('start_date'), request.args.get('end_date')
    query = Alert.query.join(User).order_by(Alert.timestamp.desc())
    if user_id: query = query.filter(Alert.user_id == user_id)
    if group_id: query = query.filter(User.group_id == group_id)
    if start_date_str: query = query.filter(Alert.timestamp >= datetime.fromisoformat(start_date_str))
    if end_date_str: query = query.filter(Alert.timestamp <= datetime.fromisoformat(end_date_str))
    alerts = query.all()
    users, groups = User.query.filter_by(role='Employee').all(), Group.query.all()
    return render_template('reports.html', alerts=alerts, users=users, groups=groups, selected_user=user_id, selected_group=group_id, start_date=start_date_str, end_date=end_date_str)

@app.route('/reports/export')
@login_required
def export_reports():
    user_id, group_id, start_date_str, end_date_str = request.args.get('user_id', type=int), request.args.get('group_id', type=int), request.args.get('start_date'), request.args.get('end_date')
    query = Alert.query.join(User).order_by(Alert.timestamp.desc())
    if user_id: query = query.filter(Alert.user_id == user_id)
    if group_id: query = query.filter(User.group_id == group_id)
    if start_date_str: query = query.filter(Alert.timestamp >= datetime.fromisoformat(start_date_str))
    if end_date_str: query = query.filter(Alert.timestamp <= datetime.fromisoformat(end_date_str))
    alerts = query.all()
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(['Timestamp', 'Employee Name', 'Employee ID', 'Group', 'Alert Type', 'Location (Lat, Lon)'])
    for alert in alerts:
        writer.writerow([alert.timestamp.strftime('%Y-%m-%d %H:%M:%S'), alert.user.name, alert.user.emp_id, alert.user.group.name if alert.user.group else 'N/A', alert.alert_type, f"{alert.lat}, {alert.lon}"])
    output.seek(0)
    return Response(output, mimetype="text/csv", headers={"Content-Disposition":"attachment;filename=alerts_report.csv"})

@app.route('/api/online_status')
@login_required
def api_online_status():
    online_ids = []
    now = datetime.utcnow()
    threshold = timedelta(minutes=2)
    stale_users = [uid for uid, seen in online_users.items() if now - seen > threshold]
    for uid in stale_users: online_users.pop(uid, None)
    for user_id, last_seen in online_users.items():
        if (now - last_seen) < threshold: online_ids.append(user_id)
    return jsonify(online_user_ids=online_ids)

@app.route('/api/update_location', methods=['POST'])
@login_required
def api_update_location():
    if current_user.role != 'Employee': return jsonify({'status': 'error', 'message': 'Not an employee'}), 403
    if not current_user.tracking_enabled: return jsonify({'status': 'error', 'message': 'Tracking is disabled by your administrator.'}), 403
    data = request.get_json()
    employee, alert_message = current_user, None
    last_loc = Location.query.filter_by(user_id=employee.id).order_by(Location.timestamp.desc()).first()
    prev_status = last_loc.status if last_loc else "unknown"
    new_status = "ungrouped"
    if employee.group:
        group = employee.group
        distance = haversine((group.location_lat, group.location_lon), (data['lat'], data['lon']), unit=Unit.METERS)
        if distance <= group.warning_radius: new_status = "inside"
        elif distance <= group.radius: new_status = "warning"
        else: new_status = "outside"

        if new_status == "warning" and prev_status == "inside":
            alert_message = "You are nearing your movement limit."
            db.session.add(Alert(user_id=employee.id, alert_type="Warning", lat=data['lat'], lon=data['lon']))
        elif new_status == "outside" and prev_status != "outside":
            alert_message = "You have left your assigned area."
            db.session.add(Alert(user_id=employee.id, alert_type="Breach", lat=data['lat'], lon=data['lon']))
        elif new_status == "inside" and prev_status != "inside":
            alert_message = "You are back within your assigned area."
            db.session.add(Alert(user_id=employee.id, alert_type="SafeReturn", lat=data['lat'], lon=data['lon']))

    new_location = Location(user_id=employee.id, lat=data['lat'], lon=data['lon'], accuracy=data.get('accuracy'), status=new_status)
    db.session.add(new_location)
    db.session.commit()
    return jsonify({'status': 'success', 'geofence_status': new_status, 'alert_message': alert_message}), 201

@app.route('/api/get_locations')
@login_required
def api_get_locations():
    if current_user.role not in ['Super Admin', 'Admin']: return jsonify({'error': 'Permission denied'}), 403
    latest_loc_subq = db.session.query(Location.user_id, func.max(Location.timestamp).label('max_ts')).group_by(Location.user_id).subquery()
    query = db.session.query(Location, User, Group).join(latest_loc_subq, (Location.user_id == latest_loc_subq.c.user_id) & (Location.timestamp == latest_loc_subq.c.max_ts)).join(User, User.id == Location.user_id).outerjoin(Group, User.group_id == Group.id)
    if current_user.role == 'Admin':
        employee_ids = [u.id for u in User.query.filter_by(created_by_id=current_user.id).all()]
        query = query.filter(User.id.in_(employee_ids))
    results = query.all()
    locations_data = [{'user_id': user.id, 'name': user.name, 'lat': loc.lat, 'lon': loc.lon, 'status': loc.status, 'timestamp': loc.timestamp.strftime('%Y-%m-%d %H:%M:%S UTC'), 'group_info': {'name': group.name, 'lat': group.location_lat, 'lon': group.location_lon, 'radius': group.radius, 'warning_radius': group.warning_radius} if group else None} for loc, user, group in results]
    return jsonify(locations_data)

@app.route('/api/get_geofence_data')
@login_required
def api_get_geofence_data():
    if current_user.role != 'Employee' or not current_user.group:
        return jsonify(None)
    group = current_user.group
    return jsonify({'lat': group.location_lat, 'lon': group.location_lon, 'radius': group.radius, 'warning_radius': group.warning_radius})

@app.route('/api/get_new_alerts')
@login_required
def api_get_new_alerts():
    if current_user.role not in ['Super Admin', 'Admin']: return jsonify({'error': 'Permission denied'}), 403
    query = Alert.query.filter_by(admin_acknowledged=False).order_by(Alert.timestamp.desc())
    alerts = [{'id': a.id, 'user_name': a.user.name, 'type': a.alert_type, 'timestamp': a.timestamp.strftime('%Y-%m-%d %H:%M:%S'), 'lat': a.lat, 'lon': a.lon} for a in query.all()]
    return jsonify(alerts)

@app.route('/api/alert/<int:alert_id>/acknowledge', methods=['POST'])
@login_required
def acknowledge_alert(alert_id):
    alert = Alert.query.get_or_404(alert_id)
    alert.admin_acknowledged = True
    log_action(current_user, f"Acknowledged alert ID {alert.id} for user {alert.user.name}.")
    db.session.commit()
    return jsonify({'status': 'success'})

@app.route('/simulation/start', methods=['POST'])
@login_required
def start_simulation():
    global simulation_thread, simulation_active
    if not simulation_active:
        simulation_active = True
        simulation_thread = threading.Thread(target=mock_movement_simulator)
        simulation_thread.daemon = True
        simulation_thread.start()
        log_action(current_user, "Started live tracking simulation.")
        db.session.commit()
        flash("Live mock movement simulation started for the first available employee.", "success")
    else:
        flash("Simulation is already running.", "info")
    return redirect(url_for('dashboard'))

@app.route('/simulation/stop', methods=['POST'])
@login_required
def stop_simulation():
    global simulation_active
    if simulation_active:
        simulation_active = False
        log_action(current_user, "Stopped live tracking simulation.")
        db.session.commit()
        flash("Live mock movement simulation stopped.", "success")
    else:
        flash("Simulation is not currently running.", "info")
    return redirect(url_for('dashboard'))

if __name__ == '__main__':
    app.run(debug=True, host='0.0.0.0', port=5000)