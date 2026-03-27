import os

# The baseline configuration. We include a dummy job that ALWAYS runs.
# This prevents GitLab from crashing when you only update the README.md.
TEMPLATE = """
stages:
  - build-and-deploy

variables:
  BASE_REGISTRY_PATH: $EXTERNAL_REGISTRY/$REPO_PROJECT

pipeline-status:
  stage: build-and-deploy
  script:
    - echo "Dynamic pipeline evaluated."
    - echo "If no other jobs are running, no EE configurations were changed in this commit. Skipping builds!"
  rules:
    - when: always
"""

JOB_TEMPLATE_BASE = """
deploy-{slug}:
  stage: build-and-deploy
  image: docker:24.0.5
  variables:
    DOCKER_HOST: "unix:///var/run/docker.sock"
    EE_SLUG: "{slug}"
    AAP_EE_NAME: "{aap_name}"

  script:
    - apk add --no-cache python3 py3-pip curl tar gzip
    - python3.12 -m venv /venv && source /venv/bin/activate
    - pip install requests ansible-builder
    
    - echo "Generating context for $EE_SLUG..."
    - cd execution-environments/$EE_SLUG
    - ansible-builder create -v 3 --output-filename Dockerfile
    
    - FULL_IMAGE_NAME=$BASE_REGISTRY_PATH/$EE_SLUG
    - UNIQUE_TAG=$(date +%F)-run-$CI_PIPELINE_IID
        
    - echo "$REGISTRY_TOKEN" | docker login $EXTERNAL_REGISTRY -u "$REGISTRY_USER" --password-stdin
    - echo "$REDHAT_REGISTRY_TOKEN" | docker login $REDHAT_REGISTRY -u "$REDHAT_REGISTRY_USER" --password-stdin
    - docker build -f context/Dockerfile -t $FULL_IMAGE_NAME:$UNIQUE_TAG context/
    
    - echo "Cleaning up dangling builder layers..."
    - docker image prune -f
    
    - echo "Installing Trivy..."
    - curl -sfL https://raw.githubusercontent.com/aquasecurity/trivy/main/contrib/install.sh | sh -s -- -b /usr/local/bin
    
    - echo "Downloading Code Quality template..."
    - curl -sfL https://raw.githubusercontent.com/aquasecurity/trivy/main/contrib/gitlab-codequality.tpl -o gitlab-codequality.tpl
    
    - echo "Generating GitLab Code Quality Report (OS Packages)..."
    - trivy image --scanners vuln --pkg-types os --format template --template "@gitlab-codequality.tpl" --output gl-codequality.json $FULL_IMAGE_NAME:$UNIQUE_TAG
    
    - echo "Printing OS Vulnerability Summary..."
    - trivy image --scanners vuln --pkg-types os --severity HIGH,CRITICAL --no-progress $FULL_IMAGE_NAME:$UNIQUE_TAG
    
    - echo "Applying Unique Tag $UNIQUE_TAG"
    - docker tag $FULL_IMAGE_NAME:$UNIQUE_TAG $FULL_IMAGE_NAME:latest
    - docker push $FULL_IMAGE_NAME:$UNIQUE_TAG
    - docker push $FULL_IMAGE_NAME:latest
    
    - cd ../../
    - export EE_NAME="$AAP_EE_NAME"
    - export EE_IMAGE_NAME_WITH_TAG="$FULL_IMAGE_NAME:$UNIQUE_TAG"
    - export REQUESTS_CA_BUNDLE="$INTERNAL_CA_CERT"
    # This line below currently it's being commented as the current AAP RBAC model does not allow
    # to scope an user to be a global EE administrator and depends on the user privileges to be limited
    # to an organization, due to this I'll rather keep this disabled until this changes.
    # - python3 update_ee.py

  artifacts:
    reports:
      codequality: execution-environments/{slug}/gl-codequality.json

  rules:
    - if: $PARENT_PIPELINE_SOURCE == "schedule"
    - if: $PARENT_PIPELINE_SOURCE == "web"
    - if: $CI_COMMIT_BRANCH == "main"
      changes:
        - "execution-environments/{slug}/**/*"
        - "update_ee.py"
"""

def main():
    output = TEMPLATE
    base_dir = "execution-environments"
    
    if not os.path.exists(base_dir):
        print(f"Directory '{base_dir}' not found. Exiting.")
        return
        
    for folder in sorted(os.listdir(base_dir)):
        folder_path = os.path.join(base_dir, folder)
        
        if os.path.isdir(folder_path):
            aap_name = f"EE - {folder.capitalize()}"
            name_file = os.path.join(folder_path, "aap_name.txt")
            if os.path.exists(name_file):
                with open(name_file, 'r') as f:
                    aap_name = f.read().strip()
            
            job_yaml = JOB_TEMPLATE_BASE.format(slug=folder, aap_name=aap_name)
            output += job_yaml
            
    with open("child-pipeline.yml", "w") as f:
        f.write(output)
        
if __name__ == "__main__":
    main()
