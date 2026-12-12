#include "workcell_alignment.hpp"

#include <QComboBox>
#include <QJsonArray>
#include <QJsonDocument>
#include <QLabel>
#include <QNetworkReply>
#include <QPushButton>
#include <QTimer>
#include <QVBoxLayout>

namespace rebot_rviz_controls {
WorkcellAlignment::WorkcellAlignment(QWidget* parent)
  : QGroupBox(tr("Workcell Alignment"), parent),
    url_(qEnvironmentVariable("REBOT_ALIGNMENT_URL",
      "http://127.0.0.1:7861/api/lerobot/b601/workcell-alignment")) {
  auto* layout = new QVBoxLayout(this);
  target_ = new QComboBox(this);
  target_->setObjectName("alignment_target");
  target_->addItem(tr("Scale and both printers"));
  target_->addItem(tr("Scale"), "scale");
  target_->addItem(tr("Left printer"), "printer_left");
  target_->addItem(tr("Right printer"), "printer_right");
  start_ = new QPushButton(tr("Align with D555"), this);
  start_->setObjectName("align_workcell");
  status_ = new QLabel(this);
  status_->setObjectName("alignment_status");
  status_->setWordWrap(true);
  layout->addWidget(target_);
  layout->addWidget(start_);
  layout->addWidget(status_);
  connect(start_, &QPushButton::clicked, this, [this] {
    target_->setEnabled(false);
    start_->setEnabled(false);
    job_.clear();
    scene_waits_ = 0;
    status_->setText(tr("Reading saved layout…"));
    request(Request::ReadRevision);
  });
}

void WorkcellAlignment::request(Request kind, const QJsonObject& body) {
  QNetworkRequest query(url_);
  query.setTransferTimeout(6000);
  query.setAttribute(QNetworkRequest::RedirectPolicyAttribute, QNetworkRequest::ManualRedirectPolicy);
  QNetworkReply* reply;
  if (kind == Request::Start) {
    query.setHeader(QNetworkRequest::ContentTypeHeader, "application/json");
    reply = network_.post(query, QJsonDocument(body).toJson(QJsonDocument::Compact));
  } else {
    reply = network_.get(query);
  }
  connect(reply, &QNetworkReply::finished, this, [this, kind, reply] {
    const QJsonObject response = QJsonDocument::fromJson(reply->readAll()).object();
    const int code = reply->attribute(QNetworkRequest::HttpStatusCodeAttribute).toInt();
    const bool success = reply->error() == QNetworkReply::NoError && code >= 200 && code < 300;
    const QString error = reply->errorString();
    reply->deleteLater();
    if (success) {
      receive(kind, response);
    } else if (kind == Request::Start && (code == 0 || code >= 500)) {
      finish(tr("Measurement acknowledgement unavailable. Check Virtual Lab before retrying."));
    } else {
      finish(response.value("detail").toString(error));
    }
  });
}

void WorkcellAlignment::receive(Request kind, const QJsonObject& response) {
  const auto job = response.value("job").toObject();
  if (kind == Request::ReadRevision) {
    const auto revision = response.value("revision");
    if (!revision.isDouble()) {
      finish(tr("The saved workcell revision is unavailable."));
      return;
    }
    const auto selected = target_->currentData();
    const QJsonArray targets = selected.isValid() ? QJsonArray{selected.toString()}
      : QJsonArray{"scale", "printer_left", "printer_right"};
    status_->setText(tr("Requesting D555 measurement…"));
    QJsonObject args{{"revision", revision}, {"targets", targets}};
    if (response.value("bed_revision").isDouble()) args.insert("bed_revision", response.value("bed_revision"));
    request(Request::Start, args);
    return;
  }
  const auto id = job.value("id").toString();
  if (kind == Request::Start) job_ = id;
  if (id.isEmpty() || id != job_) {
    finish(tr("Measurement status changed. See the latest result in Virtual Lab."));
    return;
  }
  const auto state = job.value("status").toString();
  const auto message = job.value("message").toString(tr("D555 measurement in progress…"));
  const auto moveit = response.value("environments").toObject().value("moveit").toObject();
  const auto saved = job.value("revision");
  const auto beds = job.value("bed_revision");
  const bool waiting = kind == Request::Start || state == "queued" || state == "capturing"
    || state == "measuring" || state == "saving";
  if (waiting) {
    status_->setText(message);
  } else if (saved.isDouble() && !job.value("applied").toArray().isEmpty()) {
    auto revision = QString::number(saved.toInt());
    if (beds.isDouble()) revision += tr(" / beds %1").arg(beds.toInt());
    const bool beds_applied = !beds.isDouble()
      || (moveit.value("beds_current").toBool() && moveit.value("bed_revision") == beds);
    if (moveit.value("current").toBool() && moveit.value("revision") == saved && beds_applied) {
      finish(tr("%1 — MoveIt revision %2 applied.").arg(message, revision));
      return;
    }
    if (saved != response.value("revision") || (beds.isDouble() && beds != response.value("bed_revision"))
        || ++scene_waits_ >= 15) {
      finish(tr("%1 — revision %2 saved. Check MoveIt status in Virtual Lab.").arg(message, revision));
      return;
    }
    status_->setText(tr("%1 — waiting for MoveIt revision %2…").arg(message, revision));
  } else {
    finish(message);
    return;
  }
  QTimer::singleShot(1000, this, [this] { request(Request::Poll); });
}

void WorkcellAlignment::finish(const QString& detail) {
  status_->setText(detail);
  target_->setEnabled(true);
  start_->setEnabled(true);
}
}
