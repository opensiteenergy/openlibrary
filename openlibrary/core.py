import argparse
import os
import sys
import tempfile
import yaml
import requests
import subprocess
import uuid
from filelock import FileLock
from urllib.parse import urlparse

class OpenLibrary:
    def __init__(self, target):
        self.parser = argparse.ArgumentParser(description="Open Library Generic Library Bootstrapper")
        self.parser.add_argument("input", nargs="*", help="YML file (local path or url) to process")
        self.parser.add_argument('--output', type=str, help="Override output path of generated file")
        self.args = self.parser.parse_args()
        self.output = None
        if self.args.output: self.output = self.args.output
        self.target = target
        self.local_yml = f"{str(uuid.uuid4())}.yml"
        self.is_remote = False

    def log(self, msg):
        print(f"[openlibrary] {msg}")

    def prepare_config(self):
        """Checks if target is a local file or a URL and prepares it."""
        if os.path.exists(self.target):
            self.log(f"Using local config: {self.target}")
            self.local_yml = self.target
            return True
        
        # Check if it looks like a URL
        parsed = urlparse(self.target)
        if parsed.scheme in ('http', 'https'):
            self.is_remote = True
            self.log(f"Downloading remote config from {self.target}...")
            try:
                r = requests.get(self.target, timeout=30)
                r.raise_for_status()
                with open(self.local_yml, 'w') as f:
                    f.write(r.text)
                return True
            except Exception as e:
                print(f"Error downloading YML: {e}")
                return False
        
        print(f"Error: '{self.target}' is neither a local file nor a valid URL.")
        return False

    def run(self):
        if not self.prepare_config():
            return

        # Parse YML
        try:
            with open(self.local_yml, 'r') as f:
                config = yaml.safe_load(f)
        except Exception as e:
            print(f"Error parsing YML: {e}")
            return

        # If --output used, write back to YML config
        if self.output: 
            config['output'] = self.output
            with open(self.local_yml, 'w', encoding='utf-8') as f: f.write(yaml.dump(config, default_flow_style=False))

        codebase_url = config.get('codebase')
        if not codebase_url:
            print("Error: YML missing 'codebase' parameter.")
            return

        # Extract library name
        lib_name = codebase_url.split('/')[-1].replace('.git', '').lower()
        
        # Check and Install

        lock_path = os.path.join(os.path.expanduser("~"), ".openlibrary_install.lock")
        lock = FileLock(lock_path, timeout=300)

        try:
            with lock:
                if not self.is_installed(lib_name):
                    self.log(f"Library '{lib_name}' not found. Installing...")

                    if not self.install_lib(codebase_url):
                        self.log(f"Error: Failed to install {lib_name}.")
                        return

        except TimeoutError:
            self.log("Could not acquire install lock. Another instance is busy.")
        
        # Execute
        self.log(f"Running: {lib_name} {self.local_yml}")
        try:
            # subprocess.run handles the terminal command execution
            # When running the library, we ALSO pass os.environ
            # so GDAL knows where its drivers and data are
            subprocess.run(
                [sys.executable, "-m", lib_name, self.local_yml],
                check=True,
                env=os.environ
            )            
        except subprocess.CalledProcessError as e:
            print(f"Execution failed: {e}")
        finally:
            # Clean up the temp file only if we downloaded it
            if self.is_remote and os.path.exists(self.local_yml):
                os.remove(self.local_yml)

    def is_installed(self, name):
        import importlib.util
        return importlib.util.find_spec(name) is not None

    # def install_lib(self, url):
    #     self.log(f"Attempting to install: {url}")
    #     try:
    #         # We use subprocess.run so we can catch the exit code
    #         # We pass os.environ so GDAL/PATH variables are visible to Pip
    #         subprocess.run(
    #             [sys.executable, "-m", "pip", "install", "--force-reinstall", f"git+{url}"],
    #             env=os.environ,
    #             check=True
    #         )
    #         self.log("Installation successful.")
    #         return True
    #     except subprocess.CalledProcessError as e:
    #         self.log(f"CRITICAL: Installation failed.")
    #         # This will show you exactly why it failed in the terminal
    #         return False

    def install_lib(self, url):
        self.log(f"Attempting to install: {url}")
        
        # Deal with special case of GDAL Python libary as this needs to match system's version exactly
        try:
            gdal_ver = subprocess.check_output(["gdal-config", "--version"]).decode().strip()
        except Exception:
            self.log("Warning: gdal-config not found. Proceeding without constraint.")
            gdal_ver = None

        try:
            # 2. Use a temporary file for the constraint
            with tempfile.NamedTemporaryFile(mode='w', delete=False) as f:
                if gdal_ver:
                    f.write(f"gdal=={gdal_ver}\n")
                constraint_path = f.name

            # 3. Add the constraint to a copy of the current environment
            env = os.environ.copy()
            env["PIP_CONSTRAINT"] = constraint_path

            # 4. Run the installation
            subprocess.run(
                [sys.executable, "-m", "pip", "install", "--force-reinstall", f"git+{url}"],
                env=env,
                check=True
            )
            
            os.unlink(constraint_path) # Clean up
            self.log("Installation successful.")
            return True

        except subprocess.CalledProcessError as e:
            self.log(f"CRITICAL: Installation failed.")
            return False

def main():
    if len(sys.argv) < 2:
        print("Usage: openlibrary [url_to_yml | path_to_yml]")
        sys.exit(1)
    
    bootstrapper = OpenLibrary(sys.argv[1])
    bootstrapper.run()