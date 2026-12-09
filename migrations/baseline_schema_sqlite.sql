-- The schema at 0001_baseline, for tests/test_migrations.py. Never edit: add a revision instead.
CREATE TABLE staff_users (
	id INTEGER NOT NULL, 
	email VARCHAR(255) NOT NULL, 
	name VARCHAR(120) NOT NULL, 
	password_hash VARCHAR(255) NOT NULL, 
	role VARCHAR(8) NOT NULL, 
	active BOOLEAN NOT NULL, 
	totp_secret VARCHAR(64), 
	totp_enabled_at DATETIME, 
	totp_last_step INTEGER NOT NULL, 
	recovery_codes JSON NOT NULL, 
	created_at DATETIME DEFAULT CURRENT_TIMESTAMP NOT NULL, 
	updated_at DATETIME DEFAULT CURRENT_TIMESTAMP NOT NULL, 
	PRIMARY KEY (id), 
	UNIQUE (email)
);

CREATE TABLE clients (
	id INTEGER NOT NULL, 
	wp_user_id INTEGER, 
	email VARCHAR(255) NOT NULL, 
	first_name VARCHAR(120) NOT NULL, 
	last_name VARCHAR(120) NOT NULL, 
	phone VARCHAR(40) NOT NULL, 
	preferences JSON NOT NULL, 
	staff_notes TEXT NOT NULL, 
	stripe_customer_id VARCHAR(64), 
	has_card_on_file BOOLEAN NOT NULL, 
	password_hash VARCHAR(255), 
	email_verified_at DATETIME, 
	birthday_day INTEGER, 
	birthday_month INTEGER, 
	about JSON NOT NULL, 
	about_completed_at DATETIME, 
	deletion_requested_at DATETIME, 
	deleted_at DATETIME, 
	created_at DATETIME DEFAULT CURRENT_TIMESTAMP NOT NULL, 
	updated_at DATETIME DEFAULT CURRENT_TIMESTAMP NOT NULL, 
	PRIMARY KEY (id), 
	UNIQUE (wp_user_id), 
	UNIQUE (email)
);

CREATE TABLE services (
	id INTEGER NOT NULL, 
	code VARCHAR(40) NOT NULL, 
	name VARCHAR(200) NOT NULL, 
	category VARCHAR(8) NOT NULL, 
	unit VARCHAR(20) NOT NULL, 
	price_pence INTEGER NOT NULL, 
	active BOOLEAN NOT NULL, 
	show_online BOOLEAN NOT NULL, 
	slug VARCHAR(160), 
	image VARCHAR(400) NOT NULL, 
	summary TEXT NOT NULL, 
	collections JSON NOT NULL, 
	tags JSON NOT NULL, 
	review_note TEXT NOT NULL, 
	product_category VARCHAR(80) NOT NULL, 
	sale_mode VARCHAR(20) NOT NULL, 
	service_type VARCHAR(40) NOT NULL, 
	cost_pence INTEGER, 
	price_basis VARCHAR(60) NOT NULL, 
	internal_notes TEXT NOT NULL, 
	sort INTEGER NOT NULL, 
	replaced_by_id INTEGER, 
	created_at DATETIME DEFAULT CURRENT_TIMESTAMP NOT NULL, 
	updated_at DATETIME DEFAULT CURRENT_TIMESTAMP NOT NULL, 
	PRIMARY KEY (id), 
	UNIQUE (code), 
	UNIQUE (slug)
);

CREATE TABLE slot_templates (
	id INTEGER NOT NULL, 
	weekday INTEGER NOT NULL, 
	start TIME NOT NULL, 
	"end" TIME NOT NULL, 
	window_type VARCHAR(5) NOT NULL, 
	mode VARCHAR(13) NOT NULL, 
	capacity INTEGER NOT NULL, 
	fee_pence INTEGER NOT NULL, 
	active BOOLEAN NOT NULL, 
	PRIMARY KEY (id)
);

CREATE TABLE slot_blackouts (
	id INTEGER NOT NULL, 
	day DATE NOT NULL, 
	reason VARCHAR(200) NOT NULL, 
	PRIMARY KEY (id), 
	UNIQUE (day)
);

CREATE TABLE processed_webhooks (
	id INTEGER NOT NULL, 
	event_id VARCHAR(80) NOT NULL, 
	at DATETIME DEFAULT CURRENT_TIMESTAMP NOT NULL, 
	PRIMARY KEY (id), 
	UNIQUE (event_id)
);

CREATE TABLE waitlist_entries (
	id INTEGER NOT NULL, 
	first_name VARCHAR(120) NOT NULL, 
	surname VARCHAR(120) NOT NULL, 
	email VARCHAR(255) NOT NULL, 
	source VARCHAR(60) NOT NULL, 
	created_at DATETIME DEFAULT CURRENT_TIMESTAMP NOT NULL, 
	notified_at DATETIME, 
	PRIMARY KEY (id), 
	UNIQUE (email)
);

CREATE TABLE newsletter_signups (
	id INTEGER NOT NULL, 
	email VARCHAR(255) NOT NULL, 
	page VARCHAR(200) NOT NULL, 
	created_at DATETIME DEFAULT CURRENT_TIMESTAMP NOT NULL, 
	sent_to_klaviyo_at DATETIME, 
	klaviyo_error VARCHAR(300) NOT NULL, 
	PRIMARY KEY (id), 
	UNIQUE (email)
);

CREATE TABLE packs (
	id INTEGER NOT NULL, 
	slug VARCHAR(120) NOT NULL, 
	name VARCHAR(120) NOT NULL, 
	kind VARCHAR(20) NOT NULL, 
	note TEXT NOT NULL, 
	summary TEXT NOT NULL, 
	items JSON NOT NULL, 
	months JSON NOT NULL, 
	image VARCHAR(400) NOT NULL, 
	active BOOLEAN NOT NULL, 
	show_online BOOLEAN NOT NULL, 
	sort INTEGER NOT NULL, 
	created_at DATETIME DEFAULT CURRENT_TIMESTAMP NOT NULL, 
	updated_at DATETIME DEFAULT CURRENT_TIMESTAMP NOT NULL, 
	PRIMARY KEY (id), 
	UNIQUE (slug)
);

CREATE TABLE site_settings (
	"key" VARCHAR(60) NOT NULL, 
	value TEXT NOT NULL, 
	PRIMARY KEY ("key")
);

CREATE TABLE products (
	id INTEGER NOT NULL, 
	slug VARCHAR(120) NOT NULL, 
	name VARCHAR(160) NOT NULL, 
	summary TEXT NOT NULL, 
	image VARCHAR(400) NOT NULL, 
	menu_sub VARCHAR(60) NOT NULL, 
	menu_item VARCHAR(60) NOT NULL, 
	active BOOLEAN NOT NULL, 
	sort INTEGER NOT NULL, 
	created_at DATETIME DEFAULT CURRENT_TIMESTAMP NOT NULL, 
	updated_at DATETIME DEFAULT CURRENT_TIMESTAMP NOT NULL, 
	PRIMARY KEY (id), 
	UNIQUE (slug)
);

CREATE TABLE posts (
	id INTEGER NOT NULL, 
	slug VARCHAR(160) NOT NULL, 
	kind VARCHAR(20) NOT NULL, 
	title VARCHAR(200) NOT NULL, 
	excerpt TEXT NOT NULL, 
	body TEXT NOT NULL, 
	cover_image VARCHAR(400) NOT NULL, 
	status VARCHAR(9) NOT NULL, 
	published_at DATETIME, 
	author VARCHAR(120) NOT NULL, 
	event_starts_at DATETIME, 
	event_location VARCHAR(200) NOT NULL, 
	event_theme VARCHAR(40) NOT NULL, 
	members_only BOOLEAN NOT NULL, 
	event_ends_at DATETIME, 
	event_note VARCHAR(400) NOT NULL, 
	event_link VARCHAR(400) NOT NULL, 
	event_link_label VARCHAR(60) NOT NULL, 
	event_audiences JSON NOT NULL, 
	event_price VARCHAR(160) NOT NULL, 
	event_capacity INTEGER NOT NULL, 
	event_places_each INTEGER NOT NULL, 
	event_address VARCHAR(300) NOT NULL, 
	event_address_private BOOLEAN NOT NULL, 
	event_included TEXT NOT NULL, 
	event_bring TEXT NOT NULL, 
	event_timings TEXT NOT NULL, 
	event_good_to_know TEXT NOT NULL, 
	event_quote VARCHAR(300) NOT NULL, 
	event_second_image VARCHAR(400) NOT NULL, 
	event_host_name VARCHAR(120) NOT NULL, 
	event_host_bio VARCHAR(400) NOT NULL, 
	event_host_image VARCHAR(400) NOT NULL, 
	outlet VARCHAR(120) NOT NULL, 
	external_url VARCHAR(400) NOT NULL, 
	created_at DATETIME DEFAULT CURRENT_TIMESTAMP NOT NULL, 
	updated_at DATETIME DEFAULT CURRENT_TIMESTAMP NOT NULL, 
	PRIMARY KEY (id), 
	UNIQUE (slug)
);

CREATE TABLE page_contents (
	id INTEGER NOT NULL, 
	path VARCHAR(200) NOT NULL, 
	title VARCHAR(200) NOT NULL, 
	intro TEXT NOT NULL, 
	body TEXT NOT NULL, 
	image VARCHAR(400) NOT NULL, 
	published BOOLEAN NOT NULL, 
	created_at DATETIME DEFAULT CURRENT_TIMESTAMP NOT NULL, 
	updated_at DATETIME DEFAULT CURRENT_TIMESTAMP NOT NULL, 
	PRIMARY KEY (id), 
	UNIQUE (path)
);

CREATE TABLE contact_messages (
	id INTEGER NOT NULL, 
	name VARCHAR(120) NOT NULL, 
	email VARCHAR(255) NOT NULL, 
	topic VARCHAR(60) NOT NULL, 
	message TEXT NOT NULL, 
	handled BOOLEAN NOT NULL, 
	created_at DATETIME DEFAULT CURRENT_TIMESTAMP NOT NULL, 
	PRIMARY KEY (id)
);

CREATE TABLE site_content (
	"key" VARCHAR(60) NOT NULL, 
	value JSON NOT NULL, 
	updated_at DATETIME DEFAULT CURRENT_TIMESTAMP NOT NULL, 
	updated_by VARCHAR(120) NOT NULL, 
	PRIMARY KEY ("key")
);

CREATE TABLE media (
	id INTEGER NOT NULL, 
	url VARCHAR(400) NOT NULL, 
	filename VARCHAR(200) NOT NULL, 
	alt VARCHAR(300) NOT NULL, 
	source_url VARCHAR(600) NOT NULL, 
	size_bytes INTEGER NOT NULL, 
	created_at DATETIME DEFAULT CURRENT_TIMESTAMP NOT NULL, 
	PRIMARY KEY (id), 
	UNIQUE (url)
);

CREATE TABLE atelier_locations (
	id INTEGER NOT NULL, 
	name VARCHAR(160) NOT NULL, 
	address VARCHAR(300) NOT NULL, 
	postcode VARCHAR(12) NOT NULL, 
	map_link VARCHAR(500) NOT NULL, 
	access_instructions TEXT NOT NULL, 
	status VARCHAR(10) NOT NULL, 
	available_from DATE, 
	available_to DATE, 
	weekly_hours JSON NOT NULL, 
	closure_dates JSON NOT NULL, 
	daily_capacity INTEGER, 
	members_only BOOLEAN NOT NULL, 
	created_at DATETIME DEFAULT CURRENT_TIMESTAMP NOT NULL, 
	updated_at DATETIME DEFAULT CURRENT_TIMESTAMP NOT NULL, 
	PRIMARY KEY (id)
);

CREATE TABLE service_postcodes (
	postcode VARCHAR(10) NOT NULL, 
	district VARCHAR(6) NOT NULL, 
	sector VARCHAR(8) NOT NULL, 
	source VARCHAR(30) NOT NULL, 
	added_by VARCHAR(120) NOT NULL, 
	created_at DATETIME DEFAULT CURRENT_TIMESTAMP NOT NULL, 
	PRIMARY KEY (postcode)
);

CREATE TABLE service_sectors (
	sector VARCHAR(8) NOT NULL, 
	added_by VARCHAR(120) NOT NULL, 
	created_at DATETIME DEFAULT CURRENT_TIMESTAMP NOT NULL, 
	PRIMARY KEY (sector)
);

CREATE TABLE resale_pieces (
	id INTEGER NOT NULL, 
	slug VARCHAR(160) NOT NULL, 
	title VARCHAR(160) NOT NULL, 
	designer VARCHAR(80) NOT NULL, 
	detail VARCHAR(160) NOT NULL, 
	category VARCHAR(30) NOT NULL, 
	condition VARCHAR(20) NOT NULL, 
	price_pence INTEGER NOT NULL, 
	images JSON NOT NULL, 
	description TEXT NOT NULL, 
	condition_notes TEXT NOT NULL, 
	status VARCHAR(12) NOT NULL, 
	show_online BOOLEAN NOT NULL, 
	sort INTEGER NOT NULL, 
	created_at DATETIME DEFAULT CURRENT_TIMESTAMP NOT NULL, 
	updated_at DATETIME DEFAULT CURRENT_TIMESTAMP NOT NULL, 
	PRIMARY KEY (id), 
	UNIQUE (slug)
);

CREATE TABLE addresses (
	id INTEGER NOT NULL, 
	client_id INTEGER NOT NULL, 
	label VARCHAR(60) NOT NULL, 
	line1 VARCHAR(200) NOT NULL, 
	line2 VARCHAR(200) NOT NULL, 
	city VARCHAR(100) NOT NULL, 
	postcode VARCHAR(12) NOT NULL, 
	instructions TEXT NOT NULL, 
	is_default BOOLEAN NOT NULL, 
	archived BOOLEAN NOT NULL, 
	created_at DATETIME DEFAULT CURRENT_TIMESTAMP NOT NULL, 
	updated_at DATETIME DEFAULT CURRENT_TIMESTAMP NOT NULL, 
	PRIMARY KEY (id), 
	FOREIGN KEY(client_id) REFERENCES clients (id) ON DELETE CASCADE
);

CREATE TABLE memberships (
	id INTEGER NOT NULL, 
	client_id INTEGER NOT NULL, 
	"plan" VARCHAR(7) NOT NULL, 
	status VARCHAR(9) NOT NULL, 
	stripe_subscription_id VARCHAR(64), 
	current_period_end DATETIME, 
	billing_interval VARCHAR(8), 
	paused BOOLEAN NOT NULL, 
	resumes_at DATETIME, 
	created_at DATETIME DEFAULT CURRENT_TIMESTAMP NOT NULL, 
	updated_at DATETIME DEFAULT CURRENT_TIMESTAMP NOT NULL, 
	PRIMARY KEY (id), 
	UNIQUE (client_id), 
	FOREIGN KEY(client_id) REFERENCES clients (id) ON DELETE CASCADE
);

CREATE TABLE orders (
	id INTEGER NOT NULL, 
	ref VARCHAR(12) NOT NULL, 
	client_id INTEGER NOT NULL, 
	status VARCHAR(22) NOT NULL, 
	requested_services JSON NOT NULL, 
	requested_wardrobe JSON NOT NULL, 
	requested_items JSON NOT NULL, 
	estimate_pence INTEGER, 
	client_notes TEXT NOT NULL, 
	staff_notes TEXT NOT NULL, 
	fees_pence INTEGER NOT NULL, 
	delivery_basis JSON NOT NULL, 
	credit_used_pence INTEGER NOT NULL, 
	credited_pence INTEGER NOT NULL, 
	call_notes TEXT NOT NULL, 
	return_preference VARCHAR(10) NOT NULL, 
	discount_pence INTEGER NOT NULL, 
	minimum_pence INTEGER NOT NULL, 
	payment_status VARCHAR(8) NOT NULL, 
	stripe_payment_intent_id VARCHAR(64), 
	paid_at DATETIME, 
	created_at DATETIME DEFAULT CURRENT_TIMESTAMP NOT NULL, 
	updated_at DATETIME DEFAULT CURRENT_TIMESTAMP NOT NULL, 
	PRIMARY KEY (id), 
	UNIQUE (ref), 
	FOREIGN KEY(client_id) REFERENCES clients (id)
);

CREATE TABLE login_tokens (
	id INTEGER NOT NULL, 
	client_id INTEGER NOT NULL, 
	token_hash VARCHAR(64) NOT NULL, 
	purpose VARCHAR(20) NOT NULL, 
	expires_at DATETIME NOT NULL, 
	used_at DATETIME, 
	created_at DATETIME DEFAULT CURRENT_TIMESTAMP NOT NULL, 
	PRIMARY KEY (id), 
	FOREIGN KEY(client_id) REFERENCES clients (id) ON DELETE CASCADE, 
	UNIQUE (token_hash)
);

CREATE TABLE wardrobe_items (
	id INTEGER NOT NULL, 
	client_id INTEGER NOT NULL, 
	name VARCHAR(200) NOT NULL, 
	colour VARCHAR(60) NOT NULL, 
	brand VARCHAR(80) NOT NULL, 
	fibre VARCHAR(80) NOT NULL, 
	service_id INTEGER, 
	hidden BOOLEAN NOT NULL, 
	created_at DATETIME DEFAULT CURRENT_TIMESTAMP NOT NULL, 
	updated_at DATETIME DEFAULT CURRENT_TIMESTAMP NOT NULL, 
	PRIMARY KEY (id), 
	FOREIGN KEY(client_id) REFERENCES clients (id) ON DELETE CASCADE, 
	FOREIGN KEY(service_id) REFERENCES services (id) ON DELETE SET NULL
);

CREATE TABLE product_variants (
	id INTEGER NOT NULL, 
	product_id INTEGER NOT NULL, 
	sku VARCHAR(60) NOT NULL, 
	size VARCHAR(60) NOT NULL, 
	scent VARCHAR(60) NOT NULL, 
	price_pence INTEGER NOT NULL, 
	stock INTEGER NOT NULL, 
	active BOOLEAN NOT NULL, 
	PRIMARY KEY (id), 
	FOREIGN KEY(product_id) REFERENCES products (id) ON DELETE CASCADE, 
	UNIQUE (sku)
);

CREATE TABLE shop_orders (
	id INTEGER NOT NULL, 
	ref VARCHAR(12) NOT NULL, 
	client_id INTEGER, 
	email VARCHAR(255) NOT NULL, 
	status VARCHAR(15) NOT NULL, 
	fulfilment VARCHAR(20) NOT NULL, 
	subtotal_pence INTEGER NOT NULL, 
	shipping_pence INTEGER NOT NULL, 
	total_pence INTEGER NOT NULL, 
	shipping_address JSON NOT NULL, 
	stripe_session_id VARCHAR(120), 
	paid_at DATETIME, 
	dispatched_at DATETIME, 
	tracking VARCHAR(120) NOT NULL, 
	view_key VARCHAR(32) NOT NULL, 
	stock_issue TEXT NOT NULL, 
	created_at DATETIME DEFAULT CURRENT_TIMESTAMP NOT NULL, 
	updated_at DATETIME DEFAULT CURRENT_TIMESTAMP NOT NULL, 
	PRIMARY KEY (id), 
	UNIQUE (ref), 
	FOREIGN KEY(client_id) REFERENCES clients (id) ON DELETE SET NULL
);

CREATE TABLE event_reservations (
	id INTEGER NOT NULL, 
	post_id INTEGER NOT NULL, 
	client_id INTEGER NOT NULL, 
	places INTEGER NOT NULL, 
	status VARCHAR(12) NOT NULL, 
	note VARCHAR(300) NOT NULL, 
	created_at DATETIME DEFAULT CURRENT_TIMESTAMP NOT NULL, 
	confirmed_at DATETIME, 
	cancelled_at DATETIME, 
	reminded_at DATETIME, 
	attended BOOLEAN, 
	attendance_marked_at DATETIME, 
	walk_in BOOLEAN NOT NULL, 
	PRIMARY KEY (id), 
	UNIQUE (post_id, client_id), 
	FOREIGN KEY(post_id) REFERENCES posts (id) ON DELETE CASCADE, 
	FOREIGN KEY(client_id) REFERENCES clients (id) ON DELETE CASCADE
);

CREATE TABLE atelier_changes (
	id INTEGER NOT NULL, 
	atelier_id INTEGER NOT NULL, 
	"by" VARCHAR(120) NOT NULL, 
	what TEXT NOT NULL, 
	at DATETIME DEFAULT CURRENT_TIMESTAMP NOT NULL, 
	PRIMARY KEY (id), 
	FOREIGN KEY(atelier_id) REFERENCES atelier_locations (id) ON DELETE CASCADE
);

CREATE TABLE area_waitlist (
	id INTEGER NOT NULL, 
	name VARCHAR(160) NOT NULL, 
	email VARCHAR(255) NOT NULL, 
	phone VARCHAR(40) NOT NULL, 
	postcode VARCHAR(10) NOT NULL, 
	district VARCHAR(6) NOT NULL, 
	services JSON NOT NULL, 
	client_id INTEGER, 
	created_at DATETIME DEFAULT CURRENT_TIMESTAMP NOT NULL, 
	PRIMARY KEY (id), 
	FOREIGN KEY(client_id) REFERENCES clients (id) ON DELETE SET NULL
);

CREATE TABLE deleted_orders (
	id INTEGER NOT NULL, 
	ref VARCHAR(12) NOT NULL, 
	client_id INTEGER, 
	summary TEXT NOT NULL, 
	total_pence INTEGER NOT NULL, 
	order_created_at DATETIME, 
	reason VARCHAR(300) NOT NULL, 
	deleted_by VARCHAR(120) NOT NULL, 
	deleted_at DATETIME DEFAULT CURRENT_TIMESTAMP NOT NULL, 
	PRIMARY KEY (id), 
	FOREIGN KEY(client_id) REFERENCES clients (id) ON DELETE SET NULL
);

CREATE TABLE client_occasions (
	id INTEGER NOT NULL, 
	client_id INTEGER NOT NULL, 
	day DATE NOT NULL, 
	title VARCHAR(160) NOT NULL, 
	note TEXT NOT NULL, 
	created_at DATETIME DEFAULT CURRENT_TIMESTAMP NOT NULL, 
	PRIMARY KEY (id), 
	FOREIGN KEY(client_id) REFERENCES clients (id) ON DELETE CASCADE
);

CREATE TABLE client_gestures (
	id INTEGER NOT NULL, 
	client_id INTEGER NOT NULL, 
	occasion VARCHAR(20) NOT NULL, 
	year INTEGER NOT NULL, 
	on_day DATE NOT NULL, 
	kind VARCHAR(12) NOT NULL, 
	title VARCHAR(200) NOT NULL, 
	detail TEXT NOT NULL, 
	value_pence INTEGER NOT NULL, 
	reasons JSON NOT NULL, 
	alternatives JSON NOT NULL, 
	status VARCHAR(12) NOT NULL, 
	decided_by VARCHAR(120) NOT NULL, 
	decided_at DATETIME, 
	reminded_at DATETIME, 
	sent_at DATETIME, 
	PRIMARY KEY (id), 
	UNIQUE (client_id, occasion, year), 
	FOREIGN KEY(client_id) REFERENCES clients (id) ON DELETE CASCADE
);

CREATE TABLE bookings (
	id INTEGER NOT NULL, 
	ref VARCHAR(12) NOT NULL, 
	client_id INTEGER NOT NULL, 
	order_id INTEGER, 
	template_id INTEGER, 
	kind VARCHAR(10) NOT NULL, 
	mode VARCHAR(13) NOT NULL, 
	window_type VARCHAR(5) NOT NULL, 
	address_id INTEGER, 
	starts_at DATETIME NOT NULL, 
	ends_at DATETIME NOT NULL, 
	fee_pence INTEGER NOT NULL, 
	status VARCHAR(9) NOT NULL, 
	driver_id INTEGER, 
	notes TEXT NOT NULL, 
	reminded_at DATETIME, 
	on_the_way_sent_at DATETIME, 
	atelier_id INTEGER, 
	bags INTEGER NOT NULL, 
	bags_checked JSON NOT NULL, 
	checked_in_at DATETIME, 
	missed_log JSON NOT NULL, 
	created_at DATETIME DEFAULT CURRENT_TIMESTAMP NOT NULL, 
	updated_at DATETIME DEFAULT CURRENT_TIMESTAMP NOT NULL, 
	PRIMARY KEY (id), 
	UNIQUE (ref), 
	FOREIGN KEY(client_id) REFERENCES clients (id), 
	FOREIGN KEY(order_id) REFERENCES orders (id), 
	FOREIGN KEY(template_id) REFERENCES slot_templates (id) ON DELETE SET NULL, 
	FOREIGN KEY(address_id) REFERENCES addresses (id), 
	FOREIGN KEY(driver_id) REFERENCES staff_users (id), 
	FOREIGN KEY(atelier_id) REFERENCES atelier_locations (id)
);

CREATE TABLE garments (
	id INTEGER NOT NULL, 
	order_id INTEGER NOT NULL, 
	tag_code VARCHAR(20) NOT NULL, 
	service_id INTEGER, 
	description VARCHAR(200) NOT NULL, 
	brand VARCHAR(80) NOT NULL, 
	colour VARCHAR(60) NOT NULL, 
	fibre VARCHAR(80) NOT NULL, 
	condition_notes TEXT NOT NULL, 
	price_pence INTEGER NOT NULL, 
	status VARCHAR(13) NOT NULL, 
	send_to_vault BOOLEAN NOT NULL, 
	wardrobe_item_id INTEGER, 
	created_at DATETIME DEFAULT CURRENT_TIMESTAMP NOT NULL, 
	updated_at DATETIME DEFAULT CURRENT_TIMESTAMP NOT NULL, 
	PRIMARY KEY (id), 
	FOREIGN KEY(order_id) REFERENCES orders (id) ON DELETE CASCADE, 
	UNIQUE (tag_code), 
	FOREIGN KEY(service_id) REFERENCES services (id), 
	FOREIGN KEY(wardrobe_item_id) REFERENCES wardrobe_items (id) ON DELETE SET NULL
);

CREATE TABLE shop_order_lines (
	id INTEGER NOT NULL, 
	order_id INTEGER NOT NULL, 
	variant_id INTEGER, 
	name VARCHAR(160) NOT NULL, 
	variant_label VARCHAR(160) NOT NULL, 
	unit_price_pence INTEGER NOT NULL, 
	quantity INTEGER NOT NULL, 
	PRIMARY KEY (id), 
	FOREIGN KEY(order_id) REFERENCES shop_orders (id) ON DELETE CASCADE, 
	FOREIGN KEY(variant_id) REFERENCES product_variants (id) ON DELETE SET NULL
);

CREATE TABLE order_payments (
	id INTEGER NOT NULL, 
	order_id INTEGER NOT NULL, 
	kind VARCHAR(12) NOT NULL, 
	amount_pence INTEGER NOT NULL, 
	status VARCHAR(12) NOT NULL, 
	stripe_id VARCHAR(80) NOT NULL, 
	created_at DATETIME DEFAULT CURRENT_TIMESTAMP NOT NULL, 
	PRIMARY KEY (id), 
	FOREIGN KEY(order_id) REFERENCES orders (id) ON DELETE CASCADE
);

CREATE TABLE invoices (
	id INTEGER NOT NULL, 
	number VARCHAR(20) NOT NULL, 
	order_id INTEGER, 
	client_id INTEGER, 
	order_ref VARCHAR(12) NOT NULL, 
	company VARCHAR(160) NOT NULL, 
	contact_name VARCHAR(160) NOT NULL, 
	address TEXT NOT NULL, 
	email VARCHAR(255) NOT NULL, 
	po_ref VARCHAR(80) NOT NULL, 
	issued_on DATE NOT NULL, 
	due_on DATE NOT NULL, 
	terms_days INTEGER NOT NULL, 
	lines JSON NOT NULL, 
	total_pence INTEGER NOT NULL, 
	paid_pence INTEGER NOT NULL, 
	due_pence INTEGER NOT NULL, 
	estimate BOOLEAN NOT NULL, 
	note TEXT NOT NULL, 
	created_by VARCHAR(120) NOT NULL, 
	created_at DATETIME DEFAULT CURRENT_TIMESTAMP NOT NULL, 
	sent_at DATETIME, 
	voided_at DATETIME, 
	void_reason VARCHAR(300) NOT NULL, 
	PRIMARY KEY (id), 
	UNIQUE (number), 
	FOREIGN KEY(order_id) REFERENCES orders (id) ON DELETE SET NULL, 
	FOREIGN KEY(client_id) REFERENCES clients (id) ON DELETE SET NULL
);

CREATE TABLE client_credits (
	id INTEGER NOT NULL, 
	client_id INTEGER NOT NULL, 
	order_id INTEGER, 
	amount_pence INTEGER NOT NULL, 
	reason VARCHAR(300) NOT NULL, 
	expires_at DATETIME, 
	"by" VARCHAR(120) NOT NULL, 
	created_at DATETIME DEFAULT CURRENT_TIMESTAMP NOT NULL, 
	PRIMARY KEY (id), 
	FOREIGN KEY(client_id) REFERENCES clients (id) ON DELETE CASCADE, 
	FOREIGN KEY(order_id) REFERENCES orders (id) ON DELETE SET NULL
);

CREATE TABLE garment_photos (
	id INTEGER NOT NULL, 
	garment_id INTEGER NOT NULL, 
	name VARCHAR(80) NOT NULL, 
	taken_by VARCHAR(120) NOT NULL, 
	created_at DATETIME DEFAULT CURRENT_TIMESTAMP NOT NULL, 
	PRIMARY KEY (id), 
	FOREIGN KEY(garment_id) REFERENCES garments (id) ON DELETE CASCADE
);

CREATE TABLE order_events (
	id INTEGER NOT NULL, 
	order_id INTEGER NOT NULL, 
	garment_id INTEGER, 
	status VARCHAR(40) NOT NULL, 
	note TEXT NOT NULL, 
	visible_to_client BOOLEAN NOT NULL, 
	staff_id INTEGER, 
	at DATETIME DEFAULT CURRENT_TIMESTAMP NOT NULL, 
	PRIMARY KEY (id), 
	FOREIGN KEY(order_id) REFERENCES orders (id) ON DELETE CASCADE, 
	FOREIGN KEY(garment_id) REFERENCES garments (id) ON DELETE CASCADE, 
	FOREIGN KEY(staff_id) REFERENCES staff_users (id)
);

CREATE TABLE vault_items (
	id INTEGER NOT NULL, 
	client_id INTEGER NOT NULL, 
	garment_id INTEGER, 
	tag_code VARCHAR(20) NOT NULL, 
	description VARCHAR(200) NOT NULL, 
	location VARCHAR(60) NOT NULL, 
	season VARCHAR(20) NOT NULL, 
	status VARCHAR(19) NOT NULL, 
	stored_at DATETIME DEFAULT CURRENT_TIMESTAMP NOT NULL, 
	retrieval_booking_id INTEGER, 
	retrieved_at DATETIME, 
	created_at DATETIME DEFAULT CURRENT_TIMESTAMP NOT NULL, 
	updated_at DATETIME DEFAULT CURRENT_TIMESTAMP NOT NULL, 
	PRIMARY KEY (id), 
	FOREIGN KEY(client_id) REFERENCES clients (id), 
	UNIQUE (garment_id), 
	FOREIGN KEY(garment_id) REFERENCES garments (id) ON DELETE SET NULL, 
	UNIQUE (tag_code), 
	FOREIGN KEY(retrieval_booking_id) REFERENCES bookings (id) ON DELETE SET NULL
);

CREATE INDEX ix_service_postcodes_district ON service_postcodes (district);

CREATE INDEX ix_login_tokens_client_id ON login_tokens (client_id);

CREATE INDEX ix_wardrobe_items_client_id ON wardrobe_items (client_id);

CREATE INDEX ix_product_variants_product_id ON product_variants (product_id);

CREATE INDEX ix_event_reservations_client_id ON event_reservations (client_id);

CREATE INDEX ix_event_reservations_post_id ON event_reservations (post_id);

CREATE INDEX ix_atelier_changes_atelier_id ON atelier_changes (atelier_id);

CREATE INDEX ix_area_waitlist_district ON area_waitlist (district);

CREATE INDEX ix_deleted_orders_ref ON deleted_orders (ref);

CREATE INDEX ix_client_occasions_client_id ON client_occasions (client_id);

CREATE INDEX ix_client_occasions_day ON client_occasions (day);

CREATE INDEX ix_client_gestures_client_id ON client_gestures (client_id);

CREATE INDEX ix_bookings_starts_at ON bookings (starts_at);

CREATE INDEX ix_garments_wardrobe_item_id ON garments (wardrobe_item_id);

CREATE INDEX ix_shop_order_lines_order_id ON shop_order_lines (order_id);

CREATE INDEX ix_order_payments_order_id ON order_payments (order_id);

CREATE INDEX ix_invoices_client_id ON invoices (client_id);

CREATE INDEX ix_invoices_order_id ON invoices (order_id);

CREATE INDEX ix_client_credits_client_id ON client_credits (client_id);

CREATE INDEX ix_garment_photos_garment_id ON garment_photos (garment_id);
