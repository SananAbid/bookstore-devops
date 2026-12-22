// BookVerse - CI/CD pipeline
// Fetch -> Build -> Unit test -> Docker images -> Functional (Selenium) test
//       -> Kubernetes deploy (+ rolling update, fault tolerance, HPA demos)
//       -> Prometheus/Grafana monitoring + Locust load evaluation -> Cleanup
//
// Required Jenkins configuration (created automatically by infra/aws/jenkins/casc.yaml):
//   credentials  'dockerhub-credentials'  (DockerHub username + access token)
//   global env   DOCKERHUB_USER           (DockerHub namespace for the images)
//   plugins      git, workflow-aggregator, docker-workflow, github, junit, htmlpublisher, ...

def SERVICES = ['catalog-service', 'order-service', 'frontend']
def REPOS = ['catalog-service': 'bookstore-catalog', 'order-service': 'bookstore-orders', 'frontend': 'bookstore-frontend']

pipeline {
    agent any

    triggers {
        githubPush()                       // GitHub webhook -> /github-webhook/
    }

    options {
        skipDefaultCheckout(true)          // checkout is done explicitly in "Code Fetch"
        disableConcurrentBuilds()          // one deployment to the single Minikube cluster at a time
        timestamps()
        buildDiscarder(logRotator(numToKeepStr: '15'))
        timeout(time: 120, unit: 'MINUTES')
    }

    parameters {
        booleanParam(name: 'RUN_DEMOS', defaultValue: true, description: 'Run rolling-update, fault-tolerance and HPA demonstrations')
        booleanParam(name: 'RUN_LOAD_TESTS', defaultValue: true, description: 'Run the Locust performance evaluation')
        string(name: 'CLEANUP_DELAY_MINUTES', defaultValue: '10', description: 'Minutes to keep everything running for verification before cleanup')
        booleanParam(name: 'SKIP_CLEANUP', defaultValue: false, description: 'Keep the deployment (e.g. for screenshots)')
        booleanParam(name: 'CLEANUP_ON_FAILURE', defaultValue: true, description: 'Remove resources if the pipeline fails')
    }

    environment {
        DOCKERHUB_CREDS = 'dockerhub-credentials'
        DOCKERHUB_USER  = "${env.DOCKERHUB_USER ?: 'CHANGE_ME'}"
        IMAGE_TAG       = "build-${env.BUILD_NUMBER}"
        GRAFANA_ADMIN_PASSWORD = "${env.GRAFANA_ADMIN_PASSWORD ?: 'admin'}"
        PIP_DISABLE_PIP_VERSION_CHECK = '1'
        REPORT_DIR      = 'reports'
    }

    stages {
        // ------------------------------------------------------------------ 1
        stage('Code Fetch') {
            steps {
                script {
                    def scmVars = checkout scm
                    env.GIT_COMMIT_SHORT = sh(script: 'git rev-parse --short=7 HEAD', returnStdout: true).trim()
                    env.GIT_BRANCH_NAME = (scmVars.GIT_BRANCH ?: sh(script: 'git rev-parse --abbrev-ref HEAD', returnStdout: true).trim()).replaceFirst(/^origin\//, '')
                    env.BUILD_TRIGGER = currentBuild.getBuildCauses().collect { it.shortDescription }.join(', ')
                    currentBuild.description = "${env.GIT_BRANCH_NAME}@${env.GIT_COMMIT_SHORT} -> ${env.IMAGE_TAG}"
                }
                sh '''
                    echo "================ Repository information ================"
                    echo "Repository : $(git config --get remote.origin.url)"
                    echo "Branch     : ${GIT_BRANCH_NAME}"
                    echo "Commit     : $(git rev-parse HEAD)"
                    echo "Author     : $(git log -1 --pretty=format:'%an <%ae>')"
                    echo "Message    : $(git log -1 --pretty=format:'%s')"
                    echo "Triggered  : ${BUILD_TRIGGER}"
                    echo "---------------- Recent history ----------------"
                    git log --oneline -5
                    echo "---------------- Checkout status ----------------"
                    git status --short --branch
                    echo "Checkout OK - $(git ls-files | wc -l) tracked files"
                '''
            }
        }

        // ------------------------------------------------------------------ 2
        stage('Code Build') {
            // Each microservice is built in parallel inside a python:3.12 container (Docker build agent).
            parallel {
                stage('Build catalog-service') {
                    agent { docker { image 'python:3.12-slim'; reuseNode true; args '-e HOME=/tmp' } }
                    steps { sh 'scripts/ci-build.sh catalog-service' }
                }
                stage('Build order-service') {
                    agent { docker { image 'python:3.12-slim'; reuseNode true; args '-e HOME=/tmp' } }
                    steps { sh 'scripts/ci-build.sh order-service' }
                }
                stage('Build frontend') {
                    agent { docker { image 'python:3.12-slim'; reuseNode true; args '-e HOME=/tmp' } }
                    steps { sh 'scripts/ci-build.sh frontend' }
                }
            }
            post {
                failure { echo 'Build failed - downstream stages (tests, images, deployment) will be skipped.' }
            }
        }

        // ------------------------------------------------------------------ 3
        stage('Unit Tests') {
            parallel {
                stage('Test catalog-service') {
                    agent { docker { image 'python:3.12-slim'; reuseNode true; args '-e HOME=/tmp' } }
                    steps { sh 'scripts/ci-test.sh catalog-service' }
                }
                stage('Test order-service') {
                    agent { docker { image 'python:3.12-slim'; reuseNode true; args '-e HOME=/tmp' } }
                    steps { sh 'scripts/ci-test.sh order-service' }
                }
                stage('Test frontend') {
                    agent { docker { image 'python:3.12-slim'; reuseNode true; args '-e HOME=/tmp' } }
                    steps { sh 'scripts/ci-test.sh frontend' }
                }
            }
            post {
                always {
                    junit testResults: 'services/*/reports/unit-junit.xml', allowEmptyResults: false
                    publishHTML(target: [reportName: 'Unit Test Coverage', reportDir: 'services', reportFiles: 'catalog-service/reports/coverage/index.html,order-service/reports/coverage/index.html,frontend/reports/coverage/index.html',
                                         reportTitles: 'catalog,orders,frontend', keepAll: true, alwaysLinkToLastBuild: true, allowMissing: true])
                }
                failure { echo 'Unit tests failed - images will not be built or deployed.' }
            }
        }

        // ------------------------------------------------------------------ 4
        stage('Docker Images') {
            steps {
                script {
                    def built = []
                    SERVICES.each { svc ->
                        def name = "${env.DOCKERHUB_USER}/${REPOS[svc]}"
                        // Docker Pipeline plugin: build with OCI labels for traceability
                        def img = docker.build("${name}:${env.IMAGE_TAG}",
                            "--label org.opencontainers.image.revision=${env.GIT_COMMIT_SHORT} " +
                            "--label org.opencontainers.image.version=${env.IMAGE_TAG} " +
                            "--label app=bookstore --pull services/${svc}")
                        sh "docker tag ${name}:${env.IMAGE_TAG} ${name}:${env.GIT_COMMIT_SHORT}"
                        sh "docker tag ${name}:${env.IMAGE_TAG} ${name}:latest"
                        built << img
                    }
                    docker.withRegistry('https://index.docker.io/v1/', env.DOCKERHUB_CREDS) {
                        built.each { img ->
                            img.push(env.IMAGE_TAG)
                            img.push(env.GIT_COMMIT_SHORT)
                            img.push('latest')
                        }
                    }
                }
                sh '''
                    echo "Pushed images:"
                    docker images --filter "label=app=bookstore" --format "table {{.Repository}}\\t{{.Tag}}\\t{{.ID}}\\t{{.Size}}" | grep -E "TAG|${IMAGE_TAG}|${GIT_COMMIT_SHORT}|latest"
                '''
            }
        }

        // ------------------------------------------------------------------ 5
        stage('Functional Tests (Selenium)') {
            steps {
                sh 'IMAGE_PREFIX=${DOCKERHUB_USER}/bookstore scripts/run-functional-tests.sh'
            }
            post {
                always {
                    junit testResults: 'tests/functional/reports/functional-junit.xml', allowEmptyResults: true
                    publishHTML(target: [reportName: 'Selenium Functional Tests', reportDir: 'tests/functional/reports',
                                         reportFiles: 'functional-report.html', keepAll: true, alwaysLinkToLastBuild: true, allowMissing: true])
                    archiveArtifacts artifacts: 'tests/functional/reports/screenshots/*.png, tests/functional/reports/compose-logs.txt', allowEmptyArchive: true
                }
                failure { echo 'Functional tests failed - see screenshots in the build artifacts. Deployment skipped.' }
            }
        }

        // ------------------------------------------------------------------ 6
        stage('Kubernetes Deployment') {
            stages {
                stage('Deploy to Minikube') {
                    steps {
                        sh 'scripts/ensure-minikube.sh'
                        script {
                            // Deploy the previous successful release first (if it still exists on DockerHub),
                            // so the next sub-stage can demonstrate a genuine rolling update to this build.
                            def prev = currentBuild.previousSuccessfulBuild
                            env.INITIAL_TAG = env.IMAGE_TAG
                            if (params.RUN_DEMOS && prev) {
                                def prevTag = "build-${prev.number}"
                                def exists = sh(script: "docker manifest inspect ${env.DOCKERHUB_USER}/bookstore-frontend:${prevTag} > /dev/null 2>&1", returnStatus: true) == 0
                                if (exists) { env.INITIAL_TAG = prevTag }
                            }
                            echo "Initial deployment tag: ${env.INITIAL_TAG}; release under test: ${env.IMAGE_TAG}"
                        }
                        sh 'IMAGE_TAG=${INITIAL_TAG} scripts/deploy-k8s.sh'
                    }
                }
                stage('Rolling Update') {
                    when { expression { params.RUN_DEMOS } }
                    steps { sh 'NEW_TAG=${IMAGE_TAG} scripts/demo-rolling-update.sh' }
                }
                stage('Fault Tolerance') {
                    when { expression { params.RUN_DEMOS } }
                    steps { sh 'scripts/demo-fault-tolerance.sh' }
                }
                stage('HPA Autoscaling') {
                    when { expression { params.RUN_DEMOS } }
                    steps { sh 'scripts/demo-hpa.sh' }
                }
                stage('Verify Release') {
                    steps {
                        sh '''
                            kubectl -n bookstore get deploy -o custom-columns='DEPLOYMENT:.metadata.name,IMAGE:.spec.template.spec.containers[0].image,READY:.status.readyReplicas'
                            for d in catalog-service order-service frontend; do
                              img=$(kubectl -n bookstore get deploy $d -o jsonpath='{.spec.template.spec.containers[0].image}')
                              case "$img" in *:${IMAGE_TAG}) echo "OK  $d runs $img";; *) echo "ERROR $d runs $img, expected tag ${IMAGE_TAG}"; exit 1;; esac
                            done
                        '''
                    }
                }
            }
        }

        // ------------------------------------------------------------------ 7
        stage('Monitoring (Prometheus/Grafana)') {
            stages {
                stage('Deploy Monitoring') {
                    steps { sh 'scripts/deploy-monitoring.sh' }
                }
                stage('Load Test & Performance Evaluation') {
                    when { expression { params.RUN_LOAD_TESTS } }
                    steps { sh 'load-testing/run-evaluation.sh' }
                    post {
                        always {
                            publishHTML(target: [reportName: 'Locust Load Tests', reportDir: 'reports/load',
                                                 reportFiles: '1-normal.html,2-high-no-hpa.html,3-high-hpa-warmup.html,4-high-hpa-scaled.html',
                                                 reportTitles: 'normal,high-no-hpa,high-hpa-warmup,high-hpa-scaled',
                                                 keepAll: true, alwaysLinkToLastBuild: true, allowMissing: true])
                        }
                    }
                }
            }
        }

        // ------------------------------------------------------------------ 8
        stage('Cleanup') {
            when { expression { !params.SKIP_CLEANUP } }
            steps {
                sh '''
                    IP=$(kubectl get nodes -o jsonpath='{.items[0].status.addresses[0].address}')
                    echo "Application : http://$IP:30080"
                    echo "Prometheus  : http://$IP:30090"
                    echo "Grafana     : http://$IP:30030"
                    echo "Resources stay up for ${CLEANUP_DELAY_MINUTES} minute(s) for verification..."
                '''
                sleep(time: params.CLEANUP_DELAY_MINUTES.toInteger(), unit: 'MINUTES')
                sh 'scripts/cleanup.sh'
            }
        }
    }

    post {
        always {
            archiveArtifacts artifacts: 'reports/**', allowEmptyArchive: true
        }
        failure {
            script {
                if (params.CLEANUP_ON_FAILURE) {
                    sh 'scripts/cleanup.sh || true'
                }
            }
        }
        success {
            echo "Pipeline succeeded: ${env.DOCKERHUB_USER}/bookstore-*:${env.IMAGE_TAG} built, tested, deployed and monitored."
        }
    }
}
