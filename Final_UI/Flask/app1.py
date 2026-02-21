from flask import Flask, request, jsonify
from flask_cors import CORS
import sqlite3
import hashlib
import json
import os
import re
from datetime import datetime
import easyocr
import spacy
from google import genai
from google.genai import types
from pydantic import BaseModel, Field
from serpapi import GoogleSearch
import logging
from werkzeug.utils import secure_filename
import fitz  # PyMuPDF
from dotenv import load_dotenv

# --- Configuration & Initialization ---
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

load_dotenv()

app = Flask(__name__)
CORS(app)

app.config['UPLOAD_FOLDER'] = 'uploads'
os.makedirs(app.config['UPLOAD_FOLDER'], exist_ok=True)

SERP_API_KEY = os.getenv('SERP_API_KEY')
GEMINI_API_KEY = os.getenv('GEMINI_API_KEY')

if GEMINI_API_KEY:
    client = genai.Client(api_key=GEMINI_API_KEY)
    logger.info("Gemini Client initialized successfully.")
else:
    client = None
    logger.warning("Gemini API Key not found. AI analysis will be limited.")

try:
    reader = easyocr.Reader(['en'])
    logger.info("EasyOCR initialized successfully.")
except Exception as e:
    reader = None
    logger.critical(f"Failed to initialize EasyOCR. OCR will be disabled. Error: {e}")

try:
    nlp = spacy.load("en_core_web_sm")
    logger.info("spaCy model loaded successfully.")
except IOError:
    nlp = None
    logger.warning("spaCy model not found. NER will be limited.")

# --- Helper Functions ---
def generate_verification_id():
    """Generates a unique-enough verification ID for partnerships."""
    return f"EV-{hashlib.shake_128(os.urandom(16)).hexdigest(5).upper()}"

# --- Pydantic Models ---
class GeminiAnalysisOutput(BaseModel):
    trust_score: int = Field(description="The trust score from 0 to 100.")
    summary: str = Field(description="A concise summary explaining the reasoning for the score.")

# --- Core Service Classes ---
class DatabaseManager:
    def __init__(self, db_path='edverify.db'):
        self.db_path = db_path
        self._init_database()

    def _execute(self, query, params=(), commit=False, fetch=None):
        try:
            with sqlite3.connect(self.db_path) as conn:
                conn.row_factory = sqlite3.Row # Allows accessing columns by name
                cursor = conn.cursor()
                cursor.execute(query, params)
                if commit:
                    conn.commit()
                if fetch == 'one':
                    return cursor.fetchone()
                if fetch == 'all':
                    return cursor.fetchall()
        except sqlite3.Error as e:
            logger.error(f"Database error: {e}")
            return None

    def _init_database(self):
        logger.info("Initializing database...")
        # Existing tables for certificate verification
        self._execute('''
            CREATE TABLE IF NOT EXISTS cache (
                key TEXT PRIMARY KEY, value TEXT, created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        ''')
        self._execute('''
            CREATE TABLE IF NOT EXISTS verified_claims (
                id INTEGER PRIMARY KEY AUTOINCREMENT, claim_hash TEXT UNIQUE, claim_title TEXT,
                issuing_org TEXT, trust_score INTEGER, is_suspicious INTEGER DEFAULT 0,
                verification_count INTEGER DEFAULT 1, last_verified_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        ''')
        
        # NEW: Tables for Organization Partnership Flow
        logger.info("Initializing organization-related database tables...")
        self._execute('''
            CREATE TABLE IF NOT EXISTS organizations (
                id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT UNIQUE NOT NULL,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        ''')
        self._execute('''
            CREATE TABLE IF NOT EXISTS partnerships (
                id INTEGER PRIMARY KEY AUTOINCREMENT, org_id INTEGER NOT NULL, partner_name TEXT NOT NULL,
                partnership_type TEXT NOT NULL, document_filename TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'Pending', verification_id TEXT,
                rejection_reason TEXT, created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY (org_id) REFERENCES organizations (id)
            )
        ''')
        # Add a dummy organization for testing since there's no signup flow
        self._execute("INSERT OR IGNORE INTO organizations (name) VALUES (?)", ('YourCorp Inc.',), commit=True)
        logger.info("Database initialization complete.")

    # --- Cache Methods ---
    def get_cache(self, key):
        result = self._execute('SELECT value FROM cache WHERE key = ?', (key,), fetch='one')
        return json.loads(result['value']) if result else None

    def set_cache(self, key, value):
        self._execute('INSERT OR REPLACE INTO cache (key, value) VALUES (?, ?)', (key, json.dumps(value)), commit=True)

    # --- Certificate Verification Methods ---
    def log_verified_claim(self, entities, trust_score):
        if not entities.get('companies') or not entities.get('courses'): return
        claim_title, issuing_org = entities['courses'][0], entities['companies'][0]
        claim_hash = hashlib.md5(f"{claim_title}|{issuing_org}".lower().encode()).hexdigest()
        existing = self._execute('SELECT id, verification_count FROM verified_claims WHERE claim_hash = ?', (claim_hash,), fetch='one')
        if existing:
            self._execute('UPDATE verified_claims SET trust_score = ?, verification_count = ?, last_verified_at = CURRENT_TIMESTAMP WHERE claim_hash = ?', (trust_score, existing['verification_count'] + 1, claim_hash), commit=True)
        else:
            self._execute('INSERT INTO verified_claims (claim_hash, claim_title, issuing_org, trust_score) VALUES (?, ?, ?, ?)', (claim_hash, claim_title, issuing_org, trust_score), commit=True)

    def report_suspicious_claim(self, claim_title, issuing_org):
        if not claim_title or not issuing_org: return False
        claim_hash = hashlib.md5(f"{claim_title}|{issuing_org}".lower().encode()).hexdigest()
        self._execute('UPDATE verified_claims SET is_suspicious = 1 WHERE claim_hash = ?', (claim_hash,), commit=True)
        return True

    def is_claim_suspicious(self, claim_hash):
        result = self._execute('SELECT is_suspicious FROM verified_claims WHERE claim_hash = ?', (claim_hash,), fetch='one')
        return result and result['is_suspicious'] == 1

    def get_top_verified_claims(self, limit=10):
        return self._execute('SELECT claim_title, issuing_org, verification_count, trust_score FROM verified_claims ORDER BY verification_count DESC LIMIT ?', (limit,), fetch='all')

    def get_suspicious_claims(self):
        return self._execute('SELECT claim_title, issuing_org, trust_score, last_verified_at FROM verified_claims WHERE is_suspicious = 1 ORDER BY last_verified_at DESC', fetch='all')

    # --- NEW: Organization & Partnership Methods ---
    def get_org_by_name(self, org_name):
        return self._execute('SELECT id, name FROM organizations WHERE name = ?', (org_name,), fetch='one')

    def add_partnership(self, org_id, partner_name, partnership_type, document_filename):
        query = 'INSERT INTO partnerships (org_id, partner_name, partnership_type, document_filename) VALUES (?, ?, ?, ?)'
        self._execute(query, (org_id, partner_name, partnership_type, document_filename), commit=True)
        result = self._execute('SELECT last_insert_rowid() as id', fetch='one')
        return result['id'] if result else None

    def get_partnerships_by_org_id(self, org_id):
        query = 'SELECT id, partner_name, partnership_type, status FROM partnerships WHERE org_id = ? ORDER BY created_at DESC'
        return self._execute(query, (org_id,), fetch='all')

    def get_partnership_stats_by_org_id(self, org_id):
        query = """
            SELECT
                (SELECT COUNT(*) FROM partnerships WHERE org_id = :id AND status = 'Verified') as verified,
                (SELECT COUNT(*) FROM partnerships WHERE org_id = :id AND status = 'Pending') as pending,
                (SELECT COUNT(*) FROM partnerships WHERE org_id = :id AND status = 'Rejected') as rejected
        """
        return self._execute(query, {'id': org_id}, fetch='one')
    
    def get_partnership_by_id(self, partnership_id):
        query = """
            SELECT p.id, p.partner_name, p.partnership_type, p.status, p.verification_id, p.rejection_reason, o.name as org_name
            FROM partnerships p JOIN organizations o ON p.org_id = o.id WHERE p.id = ?
        """
        return self._execute(query, (partnership_id,), fetch='one')

    def update_partnership_status(self, partnership_id, status, reason=None):
        if status == 'Verified':
            verification_id = generate_verification_id()
            query = 'UPDATE partnerships SET status = ?, verification_id = ?, rejection_reason = NULL WHERE id = ?'
            params = (status, verification_id, partnership_id)
        elif status == 'Rejected':
            query = 'UPDATE partnerships SET status = ?, rejection_reason = ?, verification_id = NULL WHERE id = ?'
            params = (status, reason, partnership_id)
        else: # For moving back to Pending, etc.
            query = 'UPDATE partnerships SET status = ? WHERE id = ?'
            params = (status, partnership_id)
        self._execute(query, params, commit=True)
        return True

class TextExtractor:
    def extract(self, file_path, file_ext):
        if file_ext in ['png', 'jpg', 'jpeg'] and reader:
            return '\n'.join(reader.readtext(file_path, detail=0)), "OCR"
        elif file_ext == 'pdf':
            try:
                with fitz.open(file_path) as doc:
                    return "".join(page.get_text() for page in doc), "PDF"
            except Exception as e:
                logger.error(f"PDF extraction failed: {e}")
                return "", "PDF"
        elif file_ext == 'txt':
            with open(file_path, 'r', encoding='utf-8', errors='ignore') as f:
                return f.read(), "Text"
        return "", "Unknown"

class EntityRecognizer:
    def recognize(self, text):
        if not nlp: return {'companies': [], 'courses': []}
        doc, courses = nlp(text), []
        companies = list(set([ent.text.strip() for ent in doc.ents if ent.label_ == "ORG"]))
        course_keywords = ['certificate of completion', 'certificate', 'course', 'program', 'completion of', 'diploma in']
        keywords_pattern = r'\b(' + '|'.join(re.escape(k) for k in course_keywords) + r')\b'
        for line in text.split('\n'):
            line = line.strip()
            if any(keyword in line.lower() for keyword in course_keywords):
                clean_line = re.sub(keywords_pattern, '', line, flags=re.IGNORECASE).strip()
                clean_line = re.sub(r'^(in|of|for)\s+', '', clean_line, flags=re.IGNORECASE).strip()
                if 2 < len(clean_line) < 100:
                    courses.append(clean_line)
        return {'companies': companies[:5], 'courses': list(set(courses))[:5]}

class VerificationService:
    def __init__(self, db_manager):
        self.db = db_manager

    def search(self, entities):
        if not entities.get('companies'): return None
        company, course = entities['companies'][0], entities['courses'][0] if entities.get('courses') else ''
        query = f'"{company}" "{course}" official certificate verification'
        cache_key = f"search_{hashlib.md5(query.encode()).hexdigest()}"
        if cached := self.db.get_cache(cache_key): return cached
        if not SERP_API_KEY:
            logger.warning("SERP API key not set. Skipping web search.")
            return []
        try:
            results = GoogleSearch({"q": query, "api_key": SERP_API_KEY, "num": 5}).get_dict()
            organic_results = results.get('organic_results', [])
            self.db.set_cache(cache_key, organic_results)
            return organic_results
        except Exception as e:
            logger.error(f"SerpAPI search failed: {e}")
            return []

    def analyze(self, entities, search_results):
        content_str = json.dumps(entities, sort_keys=True)
        cache_key = f"analysis_{hashlib.md5(content_str.encode()).hexdigest()}"

        if not client: return self._fallback_analysis(entities, search_results)

        community_warning = ""
        if entities.get('companies') and entities.get('courses'):
            claim_hash = hashlib.md5(f"{entities['courses'][0]}|{entities['companies'][0]}".lower().encode()).hexdigest()
            if self.db.is_claim_suspicious(claim_hash):
                community_warning = "CRITICAL WARNING: The community has reported this specific certificate as suspicious."

        search_context = "\n".join([f"- {res.get('title')}: {res.get('snippet')}" for res in search_results[:3]])
        prompt = f"""
        As an expert credential verifier, analyze the following certificate data. Provide a trust score from 0-100 and a concise summary explaining the reasoning.
        - Issuing Organization(s): {', '.join(entities.get('companies', ['N/A']))}
        - Certificate/Course Title(s): {', '.join(entities.get('courses', ['N/A']))}
        - Top Web Search Results: {search_context if search_context else "No relevant web search results found."}
        {community_warning}
        """
        try:
            response = client.models.generate_content(model="gemini-2.5-flash", contents=prompt, config={'response_mime_type': 'application/json', 'response_schema': GeminiAnalysisOutput, 'thinking_config': types.ThinkingConfig(thinking_budget=0)})
            analysis = json.loads(response.text)
            self.db.set_cache(cache_key, analysis)
            return analysis
        except Exception as e:
            logger.error(f"Gemini analysis failed: {e}. Using fallback.")
            return self._fallback_analysis(entities, search_results)

    def _fallback_analysis(self, entities, search_results):
        score, reasons = 20, []
        if entities.get('companies'): score += 25; reasons.append(f"Identified organization: {entities['companies'][0]}.")
        if entities.get('courses'): score += 15; reasons.append("Course title was extracted.")
        if search_results: score += 30; reasons.append(f"Found {len(search_results)} web results providing context.")
        if not entities.get('companies') or not entities.get('courses'):
            score = min(score, 30); reasons.append("Crucial information like organization or course title is missing.")
        summary = " ".join(reasons) + f" The overall digital footprint suggests a trust level of {score}/100."
        return {"trust_score": score, "summary": summary}

# --- Services Initialization ---
db = DatabaseManager()
text_extractor = TextExtractor()
entity_recognizer = EntityRecognizer()
verification_service = VerificationService(db)

# --- API Endpoints ---
@app.route('/health', methods=['GET'])
def health_check():
    db_status = 'ok' if db._execute('SELECT 1', fetch='one') else 'error'
    return jsonify({
        'status': 'healthy', 'timestamp': datetime.now().isoformat(),
        'components': { 'database': db_status, 'gemini_ai': 'ok' if client else 'disabled',
                        'easy_ocr': 'ok' if reader else 'disabled', 'spacy_ner': 'ok' if nlp else 'disabled',
                        'serp_api': 'ok' if SERP_API_KEY else 'disabled' }
    })

# --- Certificate & Community Endpoints ---
@app.route('/verify-certificate', methods=['POST'])
def verify_certificate():
    if 'certificate' not in request.files:
        return jsonify({'error': 'No certificate file provided.'}), 400

    file = request.files['certificate']
    if not file or not file.filename:
        return jsonify({'error': 'No file with a valid filename was provided.'}), 400

    filename = secure_filename(file.filename)
    file_path = os.path.join(app.config['UPLOAD_FOLDER'], filename)

    try:
        # Check for an extension before splitting
        if '.' not in filename:
            return jsonify({'error': 'Invalid filename. The file must have an extension (e.g., .pdf, .png).'}), 400
        
        file_ext = filename.rsplit('.', 1)[1].lower()
        file.save(file_path) # Save the file inside the try block

        text, _ = text_extractor.extract(file_path, file_ext)
        if not text.strip():
            # Clean up the created file before returning
            if os.path.exists(file_path):
                os.remove(file_path)
            return jsonify({'error': 'Could not extract any text from the document.'}), 400

        entities = entity_recognizer.recognize(text)
        if not entities.get('companies') or not entities.get('courses'):
            return jsonify({
                'error': 'Could not identify a clear issuing organization and course title.',
                'extracted_text_preview': text[:500]
            }), 400

        search_results = verification_service.search(entities)
        analysis = verification_service.analyze(entities, search_results)

        db.log_verified_claim(entities, analysis['trust_score'])

        return jsonify({
            'trust_score': analysis.get('trust_score'),
            'summary': analysis.get('summary'),
            'extracted_entities': entities,
            'sources': search_results,
            'verification_timestamp': datetime.now().isoformat()
        })

    except Exception as e:
        logger.exception("Unexpected error during certificate verification")
        return jsonify({'error': f'Internal server error: {str(e)}'}), 500

    finally:
        # This block ensures the uploaded file is always deleted
        if os.path.exists(file_path):
            os.remove(file_path)


@app.route('/community/top-claims', methods=['GET'])
def top_claims():
    return jsonify([dict(row) for row in db.get_top_verified_claims()])

@app.route('/community/suspicious-claims', methods=['GET'])
def suspicious_claims():
    return jsonify([dict(row) for row in db.get_suspicious_claims()])

@app.route('/community/report-claim', methods=['POST'])
def report_claim():
    data = request.get_json()
    if not data or 'claim_title' not in data or 'issuing_org' not in data:
        return jsonify({'error': 'Missing claim_title or issuing_org.'}), 400
    if db.report_suspicious_claim(data['claim_title'], data['issuing_org']):
        return jsonify({'message': 'Claim reported successfully. Thank you for contributing.'})
    return jsonify({'error': 'Could not report claim.'}), 500

# --- NEW: Endpoint to Compare Two Companies ---
@app.route('/compare-companies', methods=['POST'])
def compare_companies():
    """
    Analyzes and compares the trustworthiness of two companies based on their digital footprint.
    Expects a JSON body with keys "company_a" and "company_b".
    """
    data = request.get_json()
    if not data or 'company_a' not in data or 'company_b' not in data:
        return jsonify({'error': 'Please provide both "company_a" and "company_b" in the JSON body.'}), 400

    company_a_name = data['company_a']
    company_b_name = data['company_b']

    try:
        # Analyze Company A
        entities_a = {'companies': [company_a_name], 'courses': []}
        search_results_a = verification_service.search(entities_a)
        analysis_a = verification_service.analyze(entities_a, search_results_a)
        
        # Analyze Company B
        entities_b = {'companies': [company_b_name], 'courses': []}
        search_results_b = verification_service.search(entities_b)
        analysis_b = verification_service.analyze(entities_b, search_results_b)

        response_data = {
            'comparison_results': {
                company_a_name: {
                    'trust_score': analysis_a.get('trust_score'),
                    'summary': analysis_a.get('summary'),
                    'sources': search_results_a[:3] # Show top 3 sources for context
                },
                company_b_name: {
                    'trust_score': analysis_b.get('trust_score'),
                    'summary': analysis_b.get('summary'),
                    'sources': search_results_b[:3]
                }
            },
            'timestamp': datetime.now().isoformat()
        }
        return jsonify(response_data)

    except Exception as e:
        logger.exception("Unexpected error during company comparison")
        return jsonify({'error': f'Internal server error: {str(e)}'}), 500


# --- Organization & Partnership Flow Endpoints ---
@app.route('/organization/<org_name>/stats', methods=['GET'])
def get_organization_stats(org_name):
    org = db.get_org_by_name(org_name)
    if not org: return jsonify({'error': 'Organization not found'}), 404
    stats = db.get_partnership_stats_by_org_id(org['id'])
    if stats:
        # Placeholder for 'Trust Score Queries' as it's not in the DB model
        return jsonify({
            'verified_collaborations': stats['verified'],
            'pending_verifications': stats['pending'],
            'rejected_submissions': stats['rejected'],
            'trust_score_queries': 1402 
        })
    return jsonify({'error': 'Could not retrieve stats'}), 500

@app.route('/organization/<org_name>/partnerships', methods=['GET'])
def get_organization_partnerships(org_name):
    org = db.get_org_by_name(org_name)
    if not org: return jsonify({'error': 'Organization not found'}), 404
    partnerships = db.get_partnerships_by_org_id(org['id'])
    return jsonify([{'id': p['id'], 'partner': p['partner_name'], 'type': p['partnership_type'], 'status': p['status']} for p in partnerships])

@app.route('/organization/<org_name>/partnerships', methods=['POST'])
def submit_partnership(org_name):
    org = db.get_org_by_name(org_name)
    if not org: return jsonify({'error': 'Organization not found'}), 404
    
    # Form field names are assumed based on UI
    if 'mou_document' not in request.files: return jsonify({'error': 'No MoU/Proof document provided.'}), 400
    partner_name = request.form.get('partner_name')
    partnership_type = request.form.get('partnership_type')
    if not all([partner_name, partnership_type]): return jsonify({'error': 'Missing partner name or partnership type.'}), 400
    
    file = request.files['mou_document']
    if file.filename == '': return jsonify({'error': 'No selected file'}), 400
    
    filename = secure_filename(f"{org['id']}_{datetime.now().timestamp()}_{file.filename}")
    file_path = os.path.join(app.config['UPLOAD_FOLDER'], filename)
    file.save(file_path)

    partnership_id = db.add_partnership(org['id'], partner_name, partnership_type, filename)
    if partnership_id:
        return jsonify({'message': 'Partnership submitted successfully.', 'partnership_id': partnership_id}), 201
    else:
        if os.path.exists(file_path): os.remove(file_path)
        return jsonify({'error': 'Failed to save partnership.'}), 500

@app.route('/partnerships/<int:partnership_id>', methods=['GET'])
def get_partnership_details(partnership_id):
    partnership = db.get_partnership_by_id(partnership_id)
    if not partnership: return jsonify({'error': 'Partnership not found'}), 404
    return jsonify(dict(partnership))

# --- Admin Endpoints (for internal use to complete the flow) ---
@app.route('/admin/partnerships/<int:partnership_id>/update_status', methods=['PUT'])
def update_partnership_status_admin(partnership_id):
    data = request.get_json()
    new_status = data.get('status')
    reason = data.get('reason')

    if not new_status or new_status not in ['Verified', 'Rejected']:
        return jsonify({'error': 'Invalid status provided. Must be "Verified" or "Rejected".'}), 400
    if new_status == 'Rejected' and not reason:
        return jsonify({'error': 'A reason is required for rejection.'}), 400
    if not db.get_partnership_by_id(partnership_id):
        return jsonify({'error': 'Partnership not found'}), 404

    if db.update_partnership_status(partnership_id, new_status, reason):
        return jsonify({'message': f'Partnership status updated to {new_status}.'})
    else:
        return jsonify({'error': 'Failed to update partnership status.'}), 500

if __name__ == '__main__':
    app.run(debug=True, host='0.0.0.0', port=5000)