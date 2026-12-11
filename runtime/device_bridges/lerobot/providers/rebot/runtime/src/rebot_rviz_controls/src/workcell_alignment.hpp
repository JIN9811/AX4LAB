#pragma once

#include <QGroupBox>
#include <QJsonObject>
#include <QNetworkAccessManager>
#include <QUrl>

class QComboBox;
class QLabel;
class QPushButton;

namespace rebot_rviz_controls {
class WorkcellAlignment : public QGroupBox {
public:
  explicit WorkcellAlignment(QWidget* parent);

private:
  enum class Request { ReadRevision, Start, Poll };
  void request(Request kind, const QJsonObject& body = {});
  void receive(Request kind, const QJsonObject& response);
  void finish(const QString& detail);

  QNetworkAccessManager network_;
  QUrl url_;
  QComboBox* target_;
  QPushButton* start_;
  QLabel* status_;
  QString job_;
  int scene_waits_{0};
};
}
