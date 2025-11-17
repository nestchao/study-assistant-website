# backend/code_converter_routes.py
import json
import hashlib
from pathlib import Path
from flask import Blueprint, request, jsonify
from firebase_admin import firestore
from utils import get_file_hash, DOT_REPLACEMENT

# --- BLUEPRINT SETUP ---
code_converter_bp = Blueprint('code_converter_bp', __name__)
db = None
# --- NEW: Define collection names as constants ---
CODE_PROJECTS_COLLECTION = "code_projects"
CODE_FILES_SUBCOLLECTION = "synced_code_files"

def set_dependencies(db_instance):
    """Injects the Firestore db instance from the main app."""
    global db
    db = db_instance

# --- ROUTES (CRUD for Firestore-based file conversion) ---
@code_converter_bp.route('/code-converter/structure/<project_id>', methods=['GET'])
def get_dynamic_project_structure(project_id):
    try:
        print(f"🌳 Building dynamic file tree for code_project: {project_id}")
        
        # --- MODIFIED: Read from the correct collection ---
        manifest_ref = db.collection(CODE_PROJECTS_COLLECTION).document(project_id).collection(CODE_FILES_SUBCOLLECTION).document('_manifest')
        manifest_doc = manifest_ref.get()

        tree = {}
        file_count = 0 

        if manifest_doc.exists:
            files_map = manifest_doc.to_dict().get('files', {})
            file_count = len(files_map)
            print(f"  - Found {file_count} entries in manifest. Building tree...")
            
            for path_str, data in files_map.items():
                doc_id = data.get('doc_id')
                if not doc_id: continue
                
                parts = Path(path_str).parts
                d = tree
                for part in parts[:-1]: d = d.setdefault(part, {})
                d[parts[-1]] = doc_id
        else:
            print("  - WARNING: Manifest document does not exist for this project yet.")

        # --- MODIFIED: Read from the correct collection ---
        converted_files_coll = db.collection(CODE_PROJECTS_COLLECTION).document(project_id).collection(CODE_FILES_SUBCOLLECTION)

        print("  - Checking for special 'tree.txt' document...")
        # Note: tree.txt is a regular document
        if converted_files_coll.document('project_tree_txt').get().exists:
            tree['tree.txt'] = 'project_tree_txt'
            file_count += 1
            print("  - Found and added tree.txt to the structure.")

        print("  - Checking for special '_full_context.txt' document...")
        # Note: _full_context.txt is now a container document with a 'chunks' subcollection.
        # We check if the container document exists OR if its chunks subcollection has entries.
        full_context_doc_ref = converted_files_coll.document('project_full_context_txt')
        
        # Check if the container document exists (which the sync process guarantees)
        if full_context_doc_ref.get().exists:
            tree['_full_context.txt'] = 'project_full_context_txt'
            file_count += 1
            print("  - Found and added _full_context.txt to the structure.")
        
        print(f"  ✅ Built final tree with {file_count} total items.")
        return jsonify(tree)

    except Exception as e:
        import traceback
        error_details = traceback.format_exc()
        print(f"  ❌ CRITICAL ERROR building dynamic tree: {e}\n{error_details}")
        return jsonify({"error": str(e), "traceback": error_details}), 500

@code_converter_bp.route('/code-converter/file/<project_id>/<doc_id>', methods=['GET'])
def get_converted_file(project_id, doc_id):
    try:
        # --- MODIFIED: Read from the correct collection ---
        doc_ref = db.collection(CODE_PROJECTS_COLLECTION).document(project_id).collection(CODE_FILES_SUBCOLLECTION).document(doc_id)
        doc = doc_ref.get()
        
        if not doc.exists: 
            return jsonify({"error": "File not found"}), 404

        # Special handling for the chunked full context file
        if doc_id == 'project_full_context_txt':
            print("  - Reassembling chunked _full_context.txt...")
            chunks_ref = doc_ref.collection('chunks').order_by('order').stream()
            full_content = "".join([c.to_dict().get('content', '') for c in chunks_ref])
            
            # Return the reassembled content
            return jsonify({
                "content": full_content,
                "original_path": "_full_context.txt"
            })


        # Regular file content
        return jsonify(doc.to_dict())
    except Exception as e:
        import traceback
        print(f"Error fetching converted file {doc_id}: {traceback.format_exc()}")
        return jsonify({"error": str(e)}), 500

@code_converter_bp.route('/code-converter/file/<project_id>/<doc_id>', methods=['PUT'])
def update_converted_file(project_id, doc_id):
    data = request.json
    new_content = data.get('content')
    if new_content is None:
        return jsonify({"error": "Missing 'content' in request body"}), 400
    
    try:
        # Prevent direct updates to special files via this endpoint
        if doc_id in ['project_tree_txt', 'project_full_context_txt']:
            return jsonify({"error": "Cannot update special files directly."}), 403
            
        # --- MODIFIED: Update doc in the correct collection ---
        doc_ref = db.collection(CODE_PROJECTS_COLLECTION).document(project_id).collection(CODE_FILES_SUBCOLLECTION).document(doc_id)
        new_hash = hashlib.sha256(new_content.encode('utf-8')).hexdigest()
        
        doc_ref.update({
            'content': new_content, 'hash': new_hash,
            'timestamp': firestore.SERVER_TIMESTAMP,
        })
        return jsonify({"success": True, "message": "File updated successfully."})
    except Exception as e:
        return jsonify({"error": str(e)}), 500