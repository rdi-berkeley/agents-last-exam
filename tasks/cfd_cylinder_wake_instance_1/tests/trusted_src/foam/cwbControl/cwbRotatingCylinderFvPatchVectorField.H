/*---------------------------------------------------------------------------*\
    Cylinder Wake benchmark - rotating cylinder wall for closed-loop control
    OpenFOAM-12 (openfoam.org)

Class
    Foam::cwbRotatingCylinderFvPatchVectorField

Description
    Tangential wall velocity of a cylinder rotating about `axis` through
    `origin`:  U_wall = omega (axis x (x_f - origin)), with the component
    normal to the (polygonal) wall faces removed, exactly as in the stock
    rotatingWallVelocity condition.

    omega is taken from the registered uniformDimensionedScalarField
    "cwbOmega" when it exists (set every time step by the
    cwbControlInterface function object); otherwise from the optional
    Function1 `omega` (open loop, e.g. the start-up kick); otherwise zero.

Usage
    CYLINDER
    {
        type    cwbRotatingCylinder;
        libs    ("libcwbControl.so");
        origin  (0 0 0);
        axis    (0 0 1);
        omega   table ((0 0) (0.1 1) (0.2 0));  // optional, rad/s
        value   uniform (0 0 0);
    }

\*---------------------------------------------------------------------------*/

#ifndef cwbRotatingCylinderFvPatchVectorField_H
#define cwbRotatingCylinderFvPatchVectorField_H

#include "fixedValueFvPatchFields.H"
#include "Function1.H"

namespace Foam
{

class cwbRotatingCylinderFvPatchVectorField
:
    public fixedValueFvPatchVectorField
{
    // Private Data

        vector origin_;

        vector axis_;

        //- Optional open-loop angular velocity [rad/s] as a function of time
        autoPtr<Function1<scalar>> omega_;


public:

    TypeName("cwbRotatingCylinder");

    // Constructors

        cwbRotatingCylinderFvPatchVectorField
        (
            const fvPatch&,
            const DimensionedField<vector, volMesh>&,
            const dictionary&
        );

        cwbRotatingCylinderFvPatchVectorField
        (
            const cwbRotatingCylinderFvPatchVectorField&,
            const fvPatch&,
            const DimensionedField<vector, volMesh>&,
            const fieldMapper&
        );

        cwbRotatingCylinderFvPatchVectorField
        (
            const cwbRotatingCylinderFvPatchVectorField&
        ) = delete;

        cwbRotatingCylinderFvPatchVectorField
        (
            const cwbRotatingCylinderFvPatchVectorField&,
            const DimensionedField<vector, volMesh>&
        );

        virtual tmp<fvPatchVectorField> clone
        (
            const DimensionedField<vector, volMesh>& iF
        ) const
        {
            return tmp<fvPatchVectorField>
            (
                new cwbRotatingCylinderFvPatchVectorField(*this, iF)
            );
        }


    // Member Functions

        //- Angular velocity [rad/s] applied at the current time
        scalar omega() const;

        virtual void updateCoeffs();

        virtual void write(Ostream&) const;
};

} // End namespace Foam

#endif
