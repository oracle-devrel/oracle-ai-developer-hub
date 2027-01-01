
import oracledb
import requests
import zipfile
import io
import sys

try:
    from src.db_utils import get_db_connection
except ImportError:
    from db_utils import get_db_connection

# Configuration
ZIP_URL = "https://adwc4pm.objectstorage.us-ashburn-1.oci.customer-oci.com/p/TtH6hL2y25EypZ0-rrczRZ1aXp7v1ONbRBfCiT-BDBN8WLKQ3lgyW6RxCfIFLdA6/n/adwc4pm/b/OML-ai-models/o/all_MiniLM_L12_v2_augmented.zip"
MODEL_NAME = "ALL_MINILM_L12_V2"


def download_and_extract_model():
    print(f"📥 Downloading model from {ZIP_URL}...")
    response = requests.get(ZIP_URL)
    response.raise_for_status()
    
    print("📦 Extracting ONNX file...")
    with zipfile.ZipFile(io.BytesIO(response.content)) as z:
        # List files to find the exact name if needed, but we assume it matches
        for name in z.namelist():
            if name.endswith(".onnx"):
                print(f"   Found {name}")
                return z.read(name)
    raise ValueError("ONNX file not found in ZIP archive")

def load_onnx_model(conn, onnx_content):
    cursor = conn.cursor()
    print(f"🤖 Loading ONNX model '{MODEL_NAME}' via DBMS_VECTOR...")
    
    # Drop existing model if forced
    try:
        cursor.execute(f"BEGIN DBMS_VECTOR.DROP_ONNX_MODEL(model_name => '{MODEL_NAME}', force => true); END;")
    except oracledb.DatabaseError as e:
        print(f"   (Info: Drop failed or not needed: {e})")
        
    model_data = conn.createlob(oracledb.DB_TYPE_BLOB)
    model_data.write(onnx_content)
    cursor.execute(f"""
    BEGIN
        DBMS_VECTOR.LOAD_ONNX_MODEL(
            model_name => '{MODEL_NAME}',
            model_data => :model_data,
            metadata   => JSON('{{
                "function": "embedding",
                "embeddingOutput": "embedding",
                "input": {{ "input": ["DATA"] }}
            }}')
        );
    END;
    """, model_data=model_data)
    print(f"✅ Model '{MODEL_NAME}' loaded successfully!")

def check_model_exists(conn):
    cursor = conn.cursor()
    try:
        cursor.execute("SELECT model_name FROM user_mining_models WHERE model_name = :1", [MODEL_NAME])
        result = cursor.fetchone()
        return result is not None
    except oracledb.DatabaseError as e:
        print(f"⚠️ Error checking model existence: {e}")
        return False

def ensure_model_loaded(conn=None, force_reload=False):
    """
    Checks if the model exists in the DB. If not, downloads and loads it.
    Returns True if model is ready, False otherwise.
    """
    should_close_conn = False
    if conn is None:
        try:
            conn = get_db_connection()
            should_close_conn = True
        except Exception as e:
            print(f"❌ Database connection failed: {e}")
            return False

    try:
        if not force_reload:
            print(f"🔍 Checking for existing model '{MODEL_NAME}' in Oracle DB...")
            if check_model_exists(conn):
                print(f"✅ Model '{MODEL_NAME}' already exists. Skipping download.")
                return True
            else:
                print(f"⚠️ Model '{MODEL_NAME}' not found. Initiating automatic setup...")

        onnx_content = download_and_extract_model()
        load_onnx_model(conn, onnx_content)
        return True
    
    except Exception as e:
        print(f"❌ Error ensuring model loaded: {e}")
        return False
    finally:
        if should_close_conn:
            conn.close()

def main():
    try:
        conn = get_db_connection()
        print("🔌 Connected to Oracle DB")
        
        # Check if model already exists?
        # By default, use ensure_model_loaded logic which checks first
        success = ensure_model_loaded(conn, force_reload=True) # Keeping force=True for direct script execution as per likely intent of running THIS script directly
        
        if success:
             print("\n🎉 Success! Model is ready for use.")
        else:
             print("\n❌ Failed to load model.")
        
        conn.close()
        if not success:
            sys.exit(1)
        
    except Exception as e:
        print(f"\n❌ Error: {e}")
        sys.exit(1)

if __name__ == "__main__":
    main()
