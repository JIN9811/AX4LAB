#include <QApplication>
#include <QInputDialog>
#include <iostream>
int main(int argc, char** argv) {
  QApplication app(argc, argv);
  bool ok=false;
  const double current=argc>1 ? QString(argv[1]).toDouble() : 30.;
  const double gap=QInputDialog::getDouble(nullptr,"UTM Input range",
    "Current platen gap (mm):",current,0.,740.,2,&ok);
  if (!ok) return 1;
  std::cout << gap << std::endl;
  return 0;
}
