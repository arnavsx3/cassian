pipeline {
    agent { label 'cassian-local' }

    options {
        skipDefaultCheckout(true)
        disableConcurrentBuilds()
        timestamps()
    }

    parameters {
        booleanParam(name: 'RELEASE_ENABLED', defaultValue: true,
            description: 'Publish images and update the Argo CD release snapshot on main.')
        string(name: 'AWS_REGION', defaultValue: 'us-east-1', description: 'ECR region.')
        string(name: 'ECR_API_REPOSITORY', defaultValue: 'cassian-api', description: 'Existing API ECR repository.')
        string(name: 'ECR_WORKER_REPOSITORY', defaultValue: 'cassian-worker', description: 'Existing worker ECR repository.')
        string(name: 'HELM_VALUES_FILE', defaultValue: 'charts/cassian/values-cassian-demo.yaml',
            description: 'Non-secret values for the target environment.')
        string(name: 'GITHUB_CREDENTIALS_ID', defaultValue: 'cassian-github',
            description: 'Jenkins username/token credential with repository write access.')
        booleanParam(name: 'RUN_DRILLS', defaultValue: false,
            description: 'Run failure drills against the live environment after the other stages.')
        choice(name: 'DRILL_SCENARIO',
            choices: ['all', 'node-termination', 'spot-drain', 'pod-kill', 'controller-restart', 'spot-notice', 'chaos'],
            description: 'Drill to run when RUN_DRILLS is ticked.')
        string(name: 'DRILL_ENVIRONMENT', defaultValue: '$HOME/Projects/cassian/.cassian-local/environment.json',
            description: 'Environment file exported from Terraform for the live cluster.')
    }

    stages {
        stage('Checkout') {
            steps {
                script {
                    def source = checkout scm
                    env.SOURCE_COMMIT = source.GIT_COMMIT
                    env.RELEASE_ONLY_CHANGE = sh(returnStatus: true,
                        script: 'bash ci/is-release-commit.sh') == 0 ? 'true' : 'false'
                    if (env.RELEASE_ONLY_CHANGE == 'true') {
                        echo 'Jenkins release snapshot only; CI and image publication skipped.'
                    }
                }
            }
        }

        stage('Install dependencies') {
            when { expression { env.RELEASE_ONLY_CHANGE != 'true' } }
            steps {
                sh 'uv sync --all-groups --frozen'
            }
        }

        stage('Lint') {
            when { expression { env.RELEASE_ONLY_CHANGE != 'true' } }
            steps {
                sh 'uv run ruff check .'
            }
        }

        stage('Test') {
            when { expression { env.RELEASE_ONLY_CHANGE != 'true' } }
            environment {
                AWS_ACCESS_KEY_ID = 'test'
                AWS_SECRET_ACCESS_KEY = 'test'
                AWS_SESSION_TOKEN = 'test'
                AWS_EC2_METADATA_DISABLED = 'true'
            }
            steps {
                sh 'uv run pytest --junitxml=test-results.xml'
            }
            post {
                always {
                    junit 'test-results.xml'
                }
            }
        }

        stage('Validate Terraform') {
            when { expression { env.RELEASE_ONLY_CHANGE != 'true' } }
            steps {
                sh 'bash ci/validate-terraform.sh'
            }
        }

        stage('Validate Helm') {
            when { expression { env.RELEASE_ONLY_CHANGE != 'true' } }
            steps {
                sh '''
                    set -eu
                    helm lint charts/cassian
                    helm template cassian charts/cassian --namespace cassian > /dev/null
                    helm lint charts/cassian --values "$HELM_VALUES_FILE"
                    helm template cassian charts/cassian --namespace cassian --values "$HELM_VALUES_FILE" > /dev/null
                '''
            }
        }

        stage('Release') {
            when {
                allOf {
                    branch 'main'
                    expression { params.RELEASE_ENABLED }
                    expression { env.RELEASE_ONLY_CHANGE != 'true' }
                }
            }
            stages {
                stage('Build images') {
                    steps {
                        script {
                            def account = sh(returnStdout: true,
                                script: 'aws sts get-caller-identity --region "$AWS_REGION" --query Account --output text').trim()
                            env.ECR_REGISTRY = "${account}.dkr.ecr.${params.AWS_REGION}.amazonaws.com"
                            env.API_REPOSITORY = "${env.ECR_REGISTRY}/${params.ECR_API_REPOSITORY}"
                            env.WORKER_REPOSITORY = "${env.ECR_REGISTRY}/${params.ECR_WORKER_REPOSITORY}"
                        }
                        sh '''
                            set -eu
                            test -f "$HELM_VALUES_FILE"
                            python3 ci/images.py prepare --region "$AWS_REGION" --repository "$ECR_API_REPOSITORY" --image "$API_REPOSITORY" --revision "$SOURCE_COMMIT" --dockerfile docker/api.Dockerfile
                            python3 ci/images.py prepare --region "$AWS_REGION" --repository "$ECR_WORKER_REPOSITORY" --image "$WORKER_REPOSITORY" --revision "$SOURCE_COMMIT" --dockerfile docker/worker.Dockerfile
                        '''
                    }
                }

                stage('Scan images') {
                    steps {
                        sh '''
                            set -eu
                            trivy image --image-src docker --scanners vuln --severity HIGH,CRITICAL --ignore-unfixed --exit-code 1 "$API_REPOSITORY:$SOURCE_COMMIT"
                            trivy image --image-src docker --scanners vuln --severity HIGH,CRITICAL --ignore-unfixed --exit-code 1 "$WORKER_REPOSITORY:$SOURCE_COMMIT"
                        '''
                    }
                }

                stage('Publish images') {
                    steps {
                        sh '''
                            set -eu
                            python3 ci/images.py publish --region "$AWS_REGION" --repository "$ECR_API_REPOSITORY" --image "$API_REPOSITORY" --revision "$SOURCE_COMMIT"
                            python3 ci/images.py publish --region "$AWS_REGION" --repository "$ECR_WORKER_REPOSITORY" --image "$WORKER_REPOSITORY" --revision "$SOURCE_COMMIT"
                        '''
                        script {
                            env.API_DIGEST = sh(returnStdout: true, script: '''
                                aws ecr describe-images --region "$AWS_REGION" --repository-name "$ECR_API_REPOSITORY" \
                                    --image-ids "imageTag=$SOURCE_COMMIT" --query 'imageDetails[0].imageDigest' --output text
                            ''').trim()
                            env.WORKER_DIGEST = sh(returnStdout: true, script: '''
                                aws ecr describe-images --region "$AWS_REGION" --repository-name "$ECR_WORKER_REPOSITORY" \
                                    --image-ids "imageTag=$SOURCE_COMMIT" --query 'imageDetails[0].imageDigest' --output text
                            ''').trim()
                        }
                    }
                }

                stage('Update Argo CD release') {
                    steps {
                        withCredentials([gitUsernamePassword(credentialsId: params.GITHUB_CREDENTIALS_ID,
                            gitToolName: 'Default')]) {
                            sh 'bash ci/promote-release.sh'
                        }
                    }
                }
            }
        }
        stage('Failure drills') {
            // Drills are requested by hand, so they run even when the head of
            // main is a Jenkins release commit that skips the other stages.
            when { expression { params.RUN_DRILLS } }
            steps {
                sh '''
                    set -eu
                    uv sync --all-groups --frozen
                    environment_file=$(printf '%s' "$DRILL_ENVIRONMENT" | sed "s|^\\\$HOME|$HOME|")
                    test -f "$environment_file"
                    # After a release in this build, wait for Argo CD to roll it out first.
                    uv run python scripts/drill.py "$DRILL_SCENARIO" --environment "$environment_file" \
                        ${API_DIGEST:+--release-digest "$API_DIGEST"}
                '''
            }
            post {
                always {
                    archiveArtifacts artifacts: 'reports/drills/*', allowEmptyArchive: true
                }
            }
        }
    }
}
